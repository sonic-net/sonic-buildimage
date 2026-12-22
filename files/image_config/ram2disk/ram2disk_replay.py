#!/usr/bin/env python3
"""Usage:
  ram2disk_replay.py record-rotations SOURCE STATE_DIR -- LOGROTATE [ARGS...]
  ram2disk_replay.py {replay|commit} SOURCE MIRROR STATE_DIR
"""

import errno, fcntl, os, re, select, signal, stat, sys, time
READ_CHUNK = 64 * 1024
PIPE_BYTES = 1024 * 1024         # logrotate's messages are read in batches of up to this
BATCH_WAIT = 0.01                # seconds between batches (~10k messages fit in the pipe)
OPS_MAX_BYTES = int(os.environ.get('R2D_OPS_MAX_BYTES', 1024 * 1024))
COMPRESSORS = {b'gzip': b'.gz', b'zip': b'.zip'}
HISTORY_SEP = b'~'
HISTORY_TIME = '%Y%m%dT%H%M%S'   # UTC
HEADER_LEN = 14
NOT_STARTED = 125                # record-rotations: logrotate was not started
END = b'\0\0'                    # record terminator (fields are never empty)
OP_NAMES = (('renamed', 'R'), ('dropped (archived)', 'D'), ('kept as history', 'H'))

def log(msg):
   print('ram2disk-replay: ' + msg, file=sys.stderr)

def mark_incomplete(ops_path, reason):
   log('%s; next sync will check every file' % reason)
   with open(os.fsencode(ops_path) + b'.incomplete', 'ab'):
       pass

def unlink_if_exists(path):
   try:
       os.unlink(path)
   except FileNotFoundError:
       pass

def split_compression_ext(name):
   for ext in COMPRESSORS.values():
       if name.endswith(ext) and len(name) > len(ext):
           return name[:-len(ext)], ext
   return name, b''

class Paths:
   def __init__(self, source, state_dir, mirror=None):
       os.makedirs(state_dir, mode=0o700, exist_ok=True)
       st = os.lstat(state_dir)
       if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o700:
           raise OSError(errno.EPERM, 'runtime directory must be root-owned with mode 0700',
                         os.fsdecode(state_dir))
       self.source, self.state_dir, self.mirror = source.rstrip(b'/'), state_dir, mirror
       in_state = lambda name: os.path.join(state_dir, name)
       self.ops = in_state(b'rotate-ops')
       self.incomplete = in_state(b'rotate-ops.incomplete')
       self.drop_list = in_state(b'drop-after-sync')
       self.prev_rotated = in_state(b'rotate-prev')
   def relative(self, path):
       """Path below SOURCE, or None."""
       prefix = self.source + b'/'
       if not path.startswith(prefix) or b'/../' in path or path.endswith(b'/..'):
           return None
       return path[len(prefix):] or None

# ------------------------------------------------------------------ rotate-ops
def ops_header(done):
   return b'1%012d\0' % done

def read_ops_header(path):
   """(applying started, operations applied)."""
   with open(path, 'rb') as f:
       data = f.read(HEADER_LEN)
   if (len(data) != HEADER_LEN or data[:1] not in b'12' or not data[1:13].isdigit()
           or data[13:] != b'\0'):
       raise OSError(errno.EIO, 'invalid rotate-ops header', os.fsdecode(path))
   return data[:1] == b'2', int(data[1:13])

def ops_records(path):
   """Complete records after the header, read with a fixed-size buffer."""
   with open(path, 'rb') as f:
       f.seek(HEADER_LEN)
       rest = b''
       while True:
           chunk = f.read(READ_CHUNK)
           if not chunk:
               if rest:
                   mark_incomplete(path, 'discarding torn rotate-ops tail')
               return
           *records, rest = (rest + chunk).split(END)
           for record in records:
               yield record.split(b'\0')

def read_ops(path):
   """rotate-ops operations one by one, with S records expanded."""
   for fields in ops_records(path):
       op = fields[0]
       if op == b'S':
           prefix, suffix, hi, lo = fields[1], fields[2][1:], int(fields[3]), int(fields[4])
           for k in range(hi, lo - 1, -1):
               yield b'R', b'%s%d%s' % (prefix, k, suffix), b'%s%d%s' % (prefix, k + 1, suffix)
       elif op in (b'R', b'D'):
           yield op, fields[1], fields[2]
       elif op == b'H':
           yield op, fields[1], None
       else:
           raise OSError(errno.EIO, 'unknown rotate-ops record %r' % op)

class OpsFile:
   """Append-only writer. Every record is one write(); a record torn by a kill
   is cut off before the next append."""
   def __init__(self, paths):
       self.paths, self.fd, self.lost = paths, None, False
       try:
           os.makedirs(paths.state_dir, exist_ok=True)
           existed = os.path.exists(paths.ops)
           self.fd = os.open(paths.ops, os.O_RDWR | os.O_CREAT, 0o600)
           size = os.fstat(self.fd).st_size
           if size < HEADER_LEN:
               if existed:
                   mark_incomplete(paths.ops, 'replacing torn rotate-ops header')
               os.ftruncate(self.fd, 0)
               os.pwrite(self.fd, ops_header(0), 0)
               size = HEADER_LEN
           else:
               tail_start = max(HEADER_LEN, size - READ_CHUNK)
               tail = os.pread(self.fd, size - tail_start, tail_start)
               end = tail.rfind(END)
               keep = tail_start + end + len(END) if end >= 0 else HEADER_LEN
               if tail_start > HEADER_LEN and end < 0:
                   raise OSError(errno.EIO, 'rotate-ops tail unreadable')
               if keep != size:
                   mark_incomplete(paths.ops, 'discarding torn rotate-ops tail')
                   os.ftruncate(self.fd, keep)
                   size = keep
           self.size = size
       except OSError as err:
           self.fail('cannot open rotate-ops: %s' % err)
   def fail(self, why):
       if not self.lost or self.fd is not None:
           self.lost = True
           log('%s; rotations from now on are not recorded' % why)
           try:
               open(self.paths.incomplete, 'ab').close()
           except OSError as err:
               log('cannot mark rotations incomplete: %s' % err)
       if self.fd is not None:
           os.close(self.fd)
           self.fd = None
   def add(self, *fields):
       if self.fd is None:
           return
       record = b'\0'.join(fields) + END
       if self.size + len(record) > OPS_MAX_BYTES:
           self.fail('rotate-ops is over %d bytes' % OPS_MAX_BYTES)
           return
       try:
           os.lseek(self.fd, self.size, os.SEEK_SET)
           if os.write(self.fd, record) != len(record):
               raise OSError(errno.EIO, 'short write')
           self.size += len(record)
       except OSError as err:
           self.fail('cannot write rotate-ops: %s' % err)
   def close(self):
       if self.fd is not None:
           os.close(self.fd)
           self.fd = None

# --------------------------------------------------------- reading logrotate's log
RENAME = b'renaming '
CHAIN = re.compile(rb'^(.*\.)([0-9]+)((?:\.[A-Za-z0-9]+)?)$')
LOGSTART = re.compile(rb'logstart ([0-9]+)')

def split_to(text):
   """'A to B' -> (A, B); B is absolute, so split at the one ' to /'."""
   parts = text.split(b' to /')
   if len(parts) != 2:
       return None
   return parts[0], b'/' + parts[1]

class RotationRecorder:
   """Turns logrotate's messages into rotate-ops records. Holds at most one
   unconfirmed operation, one pending compression and one rename run."""
   def __init__(self, paths, ops):
       self.paths, self.ops = paths, ops
       self.pending = None                  # (op, a, b): reported, not yet confirmed
       self.run = None                      # [prefix, suffix, hi, lo] of renames
       self.source_prefix = paths.source + b'/'
       # dateext + delaycompress compresses the log's previous rotated file,
       # whose name only an earlier run printed: one entry per log.
       self.prev = {}
       try:
           with open(paths.prev_rotated, 'rb') as f:
               fields = f.read().split(b'\0')
           self.prev = dict(zip(fields[0:-1:2], fields[1::2]))
       except (OSError, ValueError):
           pass
       self.prev_changed = False
       self.end_section(None)
   def end_section(self, log_path, keep=None):
       self.flush_run()
       self.log_path = log_path             # the log being rotated (absolute)
       self.keep = keep                     # its rotate count, if printed
       self.failed = False                  # an error: logrotate skips the rest
       self.rotated_to = None               # target of the log's own rename/copy
       self.delayed_ext = None              # delaycompress: compressed, name unknown yet
   # emitting ---------------------------------------------------------
   def flush_run(self):
       if self.run:
           prefix, suffix, hi, lo = self.run
           self.ops.add(b'S', prefix, b'=' + suffix, b'%d' % hi, b'%d' % lo)
           self.run = None
   def emit(self, op, a, b=None):
       run = self.run
       if op == b'R' and run is not None:   # fast path: the next rename of the run
           k = run[3] - 1
           head = self.source_prefix + run[0]
           if (a == b'%s%d%s' % (head, k, run[1])
                   and b == b'%s%d%s' % (head, k + 1, run[1])):
               run[3] = k
               return
       rel_a = self.paths.relative(a)
       rel_b = self.paths.relative(b) if b is not None else None
       if op == b'R':
           if rel_a is None:
               return                       # moved in from outside SOURCE: rsync copies it
           if rel_b is None:
               op, rel_b = b'H', None       # moved out of SOURCE: gone from tmpfs
           else:
               m = CHAIN.match(rel_a)
               if m and rel_b == b'%s%d%s' % (m.group(1), int(m.group(2)) + 1, m.group(3)):
                   k = int(m.group(2))
                   run = self.run
                   if run and run[0] == m.group(1) and run[1] == m.group(3) and run[3] == k + 1:
                       run[3] = k
                   else:
                       self.flush_run()
                       self.run = [m.group(1), m.group(3), k, k]
                   return
       elif rel_a is None or (op == b'D' and rel_b is None):
           return
       self.flush_run()
       self.ops.add(op, rel_a, *([rel_b] if rel_b is not None else []))
   # confirming -------------------------------------------------------
   def settle(self, line):
       """A new message arrived: the pending operation is done unless the
       message reports that it failed."""
       if self.pending is None:
           return
       op, a, b = self.pending
       self.pending = None
       if line.startswith(b'error: '):
           return
       if (op == b'R' and line.startswith(b'old log ') and line.endswith(b' does not exist')
               and line[8:-15] == a):
           return
       self.emit(op, a, b)
   def settle_at_exit(self):
       """logrotate is gone: check the last operation on tmpfs itself."""
       if self.pending is None:
           return
       op, a, b = self.pending
       self.pending = None
       if not os.path.lexists(a) and (b is None or os.path.lexists(b)):
           self.emit(op, a, b)
       else:
           self.ops.lost = True
   # parsing ----------------------------------------------------------
   def line(self, line):
       self.settle(line)
       if line.startswith(b'rotating log '):
           text = line[len(b'rotating log '):]
           path, sep, count = text.rpartition(b', log->rotateCount is ')
           if not sep:
               path, count = text, b''
           self.end_section(path, int(count) if count.isdigit() else None)
           return
       if line.startswith((b'considering log ', b'rotating pattern: ')):
           self.end_section(None)
           return
       if self.log_path is None:
           return
       if line.startswith(b'error: '):
           self.failed = True
           self.delayed_ext = None
           self.flush_run()
           return
       if self.failed:
           return
       if line.startswith(RENAME):
           text = line[len(RENAME):]
           chain = text.endswith(b', ')
           logstart = 1
           if chain:                        # "... (logstart L, i K), "
               cut = text.rfind(b' (')
               if cut >= 0:
                   if self.delayed_ext is not None:
                       m = LOGSTART.search(text, cut)
                       if m:
                           logstart = int(m.group(1))
                   text = text[:cut]
               else:
                   text = text[:-2]
           pair = split_to(text)
           if pair is None:
               self.ops.lost = True
               return
           if self.delayed_ext is not None:
               if chain:                    # the previous log was <log>.<logstart>
                   raw = b'%s.%d' % (self.log_path, logstart)
                   self.emit(b'D', raw, raw + self.delayed_ext)
               else:
                   # dateext: no chain, so compression is over and nothing
                   # moved the archive: check the previous rotated file.
                   raw = self.prev.get(self.log_path)
                   if (raw and not os.path.lexists(raw)
                           and os.path.lexists(raw + self.delayed_ext)):
                       self.emit(b'D', raw, raw + self.delayed_ext)
                   else:
                       self.ops.lost = True
               self.delayed_ext = None
           if not chain:
               self.rotated_to = pair[1]
               if self.prev.get(self.log_path) != pair[1]:
                   self.prev[self.log_path] = pair[1]
                   self.prev_changed = True
           self.pending = (b'R', pair[0], pair[1])
       elif line.startswith((b'copying ', b'skip copying ')):
           pair = split_to(line.split(b'copying ', 1)[1])
           if pair is None:
               self.ops.lost = True
               return
           if self.keep == 0 or line.startswith(b'skip '):
               # copytruncate with rotate 0: A is truncated in place and no
               # copy is kept (logrotate >= 3.15 skips the copy; 3.20 added
               # "skip" to the message; with `mail` the copy is made, mailed
               # and removed). Keep the mirror's copy of A as history now: A
               # stays on tmpfs, so there is nothing to confirm, and if
               # truncating fails rsync just sends A again.
               self.emit(b'H', pair[0], None)
               return
           self.rotated_to = pair[1]
           self.pending = (b'R', pair[0], pair[1])
       elif line.startswith(b'removing old log '):
           self.pending = (b'H', line[len(b'removing old log '):], None)
       elif line.startswith(b'compressing log with: '):
           prog = os.path.basename(line[len(b'compressing log with: '):].split()[0])
           ext = COMPRESSORS.get(prog)
           if ext is None:
               self.ops.lost = True
           elif self.rotated_to is None:
               self.delayed_ext = ext       # delaycompress: before the chain moves
           else:
               self.pending = (b'D', self.rotated_to, self.rotated_to + ext)
   def finish(self):
       self.settle_at_exit()
       self.end_section(None)
       if self.prev_changed:
           tmp = self.paths.prev_rotated + b'.tmp'
           with open(tmp, 'wb') as f:
               for log_path, target in self.prev.items():
                   f.write(log_path + b'\0' + target + b'\0')
           os.replace(tmp, self.paths.prev_rotated)

def record_rotations(paths, argv):
   """Run logrotate with --log on a pipe; record what it did. Returns its
   exit status. Never gets in logrotate's way: on any failure of its own it
   only stops recording, and it keeps draining the pipe until logrotate exits."""
   try:
       reader, writer = os.pipe()
       try:
           fcntl.fcntl(writer, fcntl.F_SETPIPE_SZ, PIPE_BYTES)
       except OSError:
           pass                             # smaller pipe: more wake-ups, still correct
       os.set_inheritable(writer, True)
       signal.signal(signal.SIGINT, signal.SIG_IGN)     # logrotate gets them itself;
       signal.signal(signal.SIGTERM, signal.SIG_IGN)    # we wait for it either way
       try:
           pid = os.posix_spawnp(argv[0], argv + ['--log', '/dev/fd/%d' % writer], os.environ,
                                 setsigdef=(signal.SIGINT, signal.SIGTERM, signal.SIGPIPE))
       finally:
           os.close(writer)
   except Exception as err:
       log('cannot start %s: %r' % (argv[0], err))
       return NOT_STARTED                   # the wrapper then runs logrotate itself
   ops = OpsFile(paths)
   recorder = RotationRecorder(paths, ops)
   status, rest = None, b''
   def feed(chunk):
       nonlocal rest
       *lines, rest = (rest + chunk).split(b'\n')
       for line in lines:
           if ops.fd is None:
               return
           try:
               recorder.line(line)
           except Exception as err:
               ops.fail('cannot record %r: %r' % (line[:200], err))
   os.set_blocking(reader, False)
   poller = select.poll()
   poller.register(reader, select.POLLIN)
   try:
       # Stop when logrotate exits and the pipe is drained, not at EOF: a
       # daemon started by one of its scripts may inherit the pipe.
       while True:
           if status is None:
               done, st = os.waitpid(pid, os.WNOHANG)
               if done:
                   status = st
           if not poller.poll(0 if status is not None else 200):
               if status is not None:
                   break
               continue
           try:
               chunk = os.read(reader, PIPE_BYTES)
           except BlockingIOError:
               continue
           if not chunk:
               break
           feed(chunk)
           if status is None:
               # logrotate flushes every message: let them collect in the
               # pipe instead of waking up for each line
               time.sleep(BATCH_WAIT)
       if ops.fd is not None:
           if rest:
               feed(b'\n')
           try:
               recorder.finish()
           except Exception as err:
               ops.fail('cannot record the last operation: %r' % err)
       if ops.lost:
           ops.fail('a rotation could not be recorded')
   finally:
       ops.close()
       if status is None:
           status = os.waitpid(pid, 0)[1]
       os.close(reader)
   rc = os.waitstatus_to_exitcode(status)
   return 128 - rc if rc < 0 else rc

# --------------------------------------------------------------------- applying
def history_name(path):
   """<dir>/<stem>~<mtime>[<compression ext>], made unique: the name under
   which the mirror keeps a generation that tmpfs no longer has."""
   stamp = time.strftime(HISTORY_TIME, time.gmtime(os.lstat(path).st_mtime)).encode()
   parent, name = os.path.split(path)
   stem, ext = split_compression_ext(name)
   candidate, n = os.path.join(parent, stem + HISTORY_SEP + stamp + ext), 0
   while os.path.lexists(candidate):
       n += 1
       candidate = os.path.join(parent, b'%s%s%s-%d%s' % (stem, HISTORY_SEP, stamp, n, ext))
   return candidate

def keep_as_history(path):
   os.rename(path, history_name(path))

def read_drop_list(paths):
   """[kept copy, archive or '-', parking operation or '-'] triples."""
   try:
       with open(paths.drop_list, 'rb') as f:
           fields = f.read().split(b'\0')
   except FileNotFoundError:
       return []
   return [fields[i:i + 3] for i in range(0, len(fields) - 3, 3)
           if fields[i] and fields[i + 1] and fields[i + 2]]

def finish_drop_list(paths):
   """Complete or undo an interrupted end of apply_ops (see there)."""
   tmp = paths.drop_list + b'.tmp'
   if os.path.exists(tmp):
       if os.path.exists(paths.ops):
           os.unlink(tmp)                   # rotate-ops is still to finish
       else:
           os.replace(tmp, paths.drop_list)

def guarded(op, path, action):
   """Abort on any operation error, keeping rotate-ops for the next sync."""
   try:
       action()
   except OSError as err:
       log('operation %s %s failed: %s; aborting replay, rotate-ops retained for retry '
           'on next sync; persistent failures require intervention'
           % (op.decode(), os.fsdecode(path), err))
       raise

def apply_ops(paths):
   """Apply rotate-ops to the mirror from its progress count, then delete it."""
   counts = {b'R': 0, b'D': 0, b'H': 0}
   finish_drop_list(paths)
   if not os.path.exists(paths.ops):
       return counts
   resumed, done = read_ops_header(paths.ops)
   mirror = paths.mirror.rstrip(b'/') + b'/'
   made_dirs = set()
   def make_parent(dst):
       parent = os.path.dirname(dst)
       if parent not in made_dirs:
           os.makedirs(parent, exist_ok=True)
           made_dirs.add(parent)
   # Archives that parked raw copies wait for, followed through the later
   # renames on tmpfs (all of them, also those applied before a crash), so
   # that commit checks the name rsync will have copied. One entry per
   # compressed log, so this stays small.
   drops = read_drop_list(paths)
   waiting = {}
   for i, (kept, archive, _) in enumerate(drops):
       if archive != b'-':
           waiting.setdefault(archive, []).append(i)
   def after_park(i, n):
       parked_at = drops[i][2]
       return parked_at == b'-' or n > int(parked_at)
   def follow(n, op, a, b):
       if op == b'H' or b is not None:      # a file now at b (or a gone): archives replaced
           gone = a if op == b'H' else b
           for i in [i for i in waiting.get(gone, ()) if after_park(i, n)]:
               drops[i][1] = b'-'           # archive gone: keep the copy as history
               waiting[gone].remove(i)
       if op == b'R' and a in waiting:
           for i in [i for i in waiting[a] if after_park(i, n)]:
               drops[i][1] = b
               waiting[a].remove(i)
               waiting.setdefault(b, []).append(i)
   fd = os.open(paths.ops, os.O_WRONLY)
   try:
       if not resumed and os.pwrite(fd, b'2', 0) != 1:
           raise OSError(errno.EIO, 'short replay progress write')
       for n, (op, a, b) in enumerate(read_ops(paths.ops)):
           follow(n, op, a, b)
           if n < done:
               continue
           maybe_done = resumed and n == done    # interrupted after it, before counting it
           src = mirror + a
           src_there = os.path.lexists(src)
           if op == b'H':
               if src_there:
                   guarded(op, src, lambda: keep_as_history(src))
                   counts[b'H'] += 1
           else:
               dst = mirror + b
               if os.path.lexists(dst) and not (maybe_done and not src_there):
                   # tmpfs now has a different file at b: keep the mirror's
                   guarded(op, dst, lambda: keep_as_history(dst))
                   counts[b'H'] += 1
               if src_there and op == b'R':
                   def rename():
                       make_parent(dst)
                       os.rename(src, dst)
                   guarded(op, src, rename)
                   counts[b'R'] += 1
               elif src_there:                  # D: park the raw copy until b is on disk
                   def park():
                       kept = history_name(src)
                       with open(paths.drop_list, 'ab') as f:
                           f.write(kept + b'\0' + b + b'\0' + b'%d' % n + b'\0')
                       os.rename(src, kept)
                       drops.append([kept, b, b'%d' % n])
                       waiting.setdefault(b, []).append(len(drops) - 1)
                   guarded(op, src, park)
                   counts[b'D'] += 1
           if os.pwrite(fd, b'%012d' % (n + 1), 1) != 12:
               raise OSError(errno.EIO, 'short replay progress write')
   finally:
       os.close(fd)
   # rotate-ops is done, so every archive name is now final. Write them,
   # then delete rotate-ops, then install them: a crash in between leaves
   # either rotate-ops (redone in full) or the new list (installed by
   # finish_drop_list), never final names that would be followed twice.
   if drops:
       tmp = paths.drop_list + b'.tmp'
       with open(tmp, 'wb') as f:
           for kept, archive, _ in drops:
               f.write(kept + b'\0' + archive + b'\0-\0')
   os.unlink(paths.ops)
   finish_drop_list(paths)
   return counts

def is_gzip_holding(path, size):
   """A gzip archive's trailer says it holds at least `size` bytes (mod 2^32)."""
   if not path.endswith(b'.gz'):
       return True
   try:
       with open(path, 'rb') as f:
           f.seek(-4, os.SEEK_END)
           isize = int.from_bytes(f.read(4), 'little')
   except OSError:
       return False
   return size >= 1 << 32 or isize >= size

def drop_archived_copies(paths):
   """Delete parked raw copies whose archive is now on disk, complete."""
   for kept, archive, _ in read_drop_list(paths):
       if archive == b'-':
           continue                         # archive gone: the copy stays as history
       try:
           live = os.path.join(paths.source, archive)
           st = os.lstat(live)
           done = (os.path.isfile(live) and
                   os.lstat(os.path.join(paths.mirror, archive)).st_size == st.st_size and
                   is_gzip_holding(live, os.lstat(kept).st_size))
       except OSError:
           done = False                     # archive gone or not on disk: keep the copy
       if done:
           unlink_if_exists(kept)
   unlink_if_exists(paths.drop_list)

# --------------------------------------------------------------------- commands
def replay(paths):
   os.makedirs(paths.mirror, exist_ok=True)
   if os.path.exists(paths.incomplete):    # ram2disk.sh removes it after a full rsync
       log('some rotations were not recorded; rsync checks every file this time, '
           'and generations tmpfs dropped meanwhile may not be kept as history')
   counts = apply_ops(paths)
   done = ['%d %s' % (counts[op.encode()], name) for name, op in OP_NAMES if counts[op.encode()]]
   if done:
       print('replayed: ' + ', '.join(done))

def commit(paths):
   """After a successful rsync, delete raw copies whose archive is on disk."""
   if os.path.exists(paths.ops):
       raise OSError(errno.EBUSY, 'a replay is pending', os.fsdecode(paths.ops))
   finish_drop_list(paths)
   drop_archived_copies(paths)

def main(argv):
   os.umask(0o077)
   try:
       if len(argv) >= 6 and argv[1] == 'record-rotations' and argv[4] == '--':
           return record_rotations(Paths(os.fsencode(argv[2]), os.fsencode(argv[3])), argv[5:])
       if len(argv) == 5 and argv[1] in ('replay', 'commit'):
           source, mirror, state = map(os.fsencode, argv[2:])
           paths = Paths(source, state, mirror)
           (replay if argv[1] == 'replay' else commit)(paths)
           return 0
   except OSError as err:
       log('%s failed: %s' % (argv[1], err))
       return 1
   print('usage: %s record-rotations SOURCE STATE_DIR -- LOGROTATE [ARGS...]\n'
         '       %s {replay|commit} SOURCE MIRROR STATE_DIR' % (argv[0], argv[0]), file=sys.stderr)
   return 2

if __name__ == '__main__':
   sys.exit(main(sys.argv))
