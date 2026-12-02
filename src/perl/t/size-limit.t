use strict;
use warnings;
use Test::More;
use File::Spec;
use File::Temp qw(tempdir);
use Cwd qw(getcwd);
use IO::File;
use IO::Compress::Gzip qw(gzip $GzipError);
use Archive::Tar;

my $directory = tempdir(CLEANUP => 1);
local $Archive::Tar::WARN = 0;
my $fixture = 0;

sub archive {
    my (@sizes) = @_;
    my $path = File::Spec->catfile($directory, ++$fixture . '.tar');
    my $tar = Archive::Tar->new;
    for my $index (0 .. $#sizes) {
        $tar->add_data("entry-$index.txt", 'x' x $sizes[$index]);
    }
    $tar->write($path) or die $tar->error;
    return $path;
}

subtest 'policy and padded boundaries' => sub {
    is($Archive::Tar::MAX_FILE_SIZE, 1024 * 1024 * 1024, 'finite upstream-compatible default');
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    for my $size (0, 1, 511, 512) {
        my $tar = Archive::Tar->new;
        ok($tar->read(archive($size)), "accepts $size bytes");
        is(length($tar->get_content('entry-0.txt')), $size, 'content preserved');
    }
    my $tar = Archive::Tar->new;
    ok(!$tar->read(archive(513)), 'rejects next padded block');
    like($tar->error, qr/exceeds MAX_FILE_SIZE/, 'explicit error');
    is_deeply([$tar->list_files], [], 'rejected entry not accepted');
    local $Archive::Tar::MAX_FILE_SIZE = 513;
    ok(!$tar->read(archive(513)), 'padding counts against non-aligned policy');
    local $Archive::Tar::MAX_FILE_SIZE = 0;
    ok($tar->read(archive(513)), 'explicit trusted-input opt-out');
};

{
    package CountingHandle;
    our @ISA = ('IO::File');
    our @reads;
    sub read {
        push @reads, $_[2];
        die "unexpected large read" if $_[2] > 1024;
        return shift->SUPER::read(@_);
    }
}

subtest 'handle rejection occurs before payload read and is terminal' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    my $handle = CountingHandle->new(archive(513, 1), 'r') or die $!;
    local @CountingHandle::reads;
    my $tar = Archive::Tar->new;
    ok(!$tar->read($handle), 'handle fails explicitly');
    is_deeply(\@CountingHandle::reads, [512], 'only first header read');
    is_deeply([$tar->list_files], [], 'no rejected or subsequent entry');
    $handle->close;
};

subtest 'large declared size is mocked, never allocated' => sub {
    my $size = Archive::Tar::File->can('size');
    no warnings 'redefine';
    local *Archive::Tar::File::size = sub {
        return $size->(@_) if @_ > 1;
        return 6 * 1024 * 1024 * 1024;
    };
    my $path;
    {
        local *Archive::Tar::File::size = $size;
        $path = archive(1);
    }
    my $handle = CountingHandle->new($path, 'r') or die $!;
    local @CountingHandle::reads;
    my $tar = Archive::Tar->new;
    ok(!$tar->read($handle), 'mocked declaration rejected with default cap');
    like($tar->error, qr/exceeds MAX_FILE_SIZE/, 'size-policy error, not read failure');
    is_deeply(\@CountingHandle::reads, [512], 'no large read requested');
    $handle->close;
};

subtest 'filters and MD5 cannot resume past rejection' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    for my $options ({filter => qr/never-matches/},
                     {filter_cb => sub { 0 }}, {md5 => 1}) {
        my $handle = CountingHandle->new(archive(513, 1), 'r') or die $!;
        local @CountingHandle::reads;
        my $tar = Archive::Tar->new;
        ok(!$tar->read($handle, 0, $options), 'filtered read rejected');
        like($tar->error, qr/exceeds MAX_FILE_SIZE/, 'same explicit error');
        is_deeply(\@CountingHandle::reads, [512], 'body not consumed or reinterpreted');
        $handle->close;
    }
};

subtest 'public convenience APIs terminate consistently' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    my $path = archive(513, 1);
    my $tar = Archive::Tar->new($path);
    ok(!$tar, 'constructor rejects oversized input');
    like(Archive::Tar->error, qr/exceeds MAX_FILE_SIZE/, 'constructor exposes error');
    is_deeply([Archive::Tar->list_archive($path)], [], 'listing does not return later entry');
    my $next = Archive::Tar->iter($path);
    ok(!$next->(), 'iterator rejects');
    ok(!$next->(), 'iterator stays exhausted');
    like(Archive::Tar->error, qr/exceeds MAX_FILE_SIZE/, 'iterator exposes error');

    my $cwd = getcwd();
    my $extraction = tempdir(DIR => $directory);
    chdir($extraction) or die $!;
    my $result = Archive::Tar->extract_archive($path);
    chdir($cwd) or die $!;
    ok(!$result, 'extraction reports failure');
    is_deeply([glob("$extraction/*")], [], 'no rejected or subsequent extraction');
};

subtest 'compressed and non-seekable input' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    for my $size (1, 513) {
        my $path = archive($size);
        my $compressed = "$path.gz";
        gzip($path => $compressed) or die $GzipError;
        my $tar = Archive::Tar->new;
        is(!!$tar->read($compressed, 1), $size == 1 ? 1 : '', 'compressed input obeys same bound');
        like($tar->error, qr/exceeds MAX_FILE_SIZE/, 'compressed rejection explicit') if $size > 512;
    }
    my $path = archive(513, 1);
    open my $input, '<', $path or die $!;
    my $bytes = do { local $/; <$input> };
    close $input;
    pipe(my $reader, my $writer) or die $!;
    print {$writer} $bytes or die $!;
    close $writer or die $!;
    my $tar = Archive::Tar->new;
    ok(!$tar->read($reader), 'non-seekable input rejected');
    like($tar->error, qr/exceeds MAX_FILE_SIZE/, 'non-seekable rejection explicit');
    close $reader;
};

subtest 'earlier accepted entries are not returned as read success' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    my $path = archive(1, 513, 1);
    my $tar = Archive::Tar->new;
    ok(!$tar->read($path), 'whole read fails rather than returning a partial archive');
    is_deeply([$tar->list_files], [], 'partial read not committed to object');
    my $next = Archive::Tar->iter($path);
    is($next->()->name, 'entry-0.txt', 'earlier iterator result retained');
    ok(!$next->(), 'oversized entry terminates iterator');
    ok(!$next->(), 'later valid entry never returned');
};

subtest 'metadata content is bounded before it is read' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    my $path = File::Spec->catfile($directory, ++$fixture . '.tar');
    my $tar = Archive::Tar->new;
    $tar->add_data('n' x 600, 'x');
    $tar->write($path) or die $tar->error;
    my $handle = CountingHandle->new($path, 'r') or die $!;
    local @CountingHandle::reads;
    ok(!$tar->read($handle), 'long-name metadata exceeding the cap is rejected');
    like($tar->error, qr/exceeds MAX_FILE_SIZE/, 'metadata rejection explicit');
    is_deeply(\@CountingHandle::reads, [512], 'metadata body not read');
    $handle->close;
};

subtest 'streaming extraction does not promise rollback' => sub {
    local $Archive::Tar::MAX_FILE_SIZE = 512;
    my $path = archive(1, 513, 1);
    my $cwd = getcwd();
    my $extraction = tempdir(DIR => $directory);
    chdir($extraction) or die $!;
    my $result = Archive::Tar->extract_archive($path);
    chdir($cwd) or die $!;
    ok(!$result, 'partial extraction is still reported as a failure');
    ok(-f File::Spec->catfile($extraction, 'entry-0.txt'), 'earlier legitimate extraction retained');
    ok(!-e File::Spec->catfile($extraction, 'entry-1.txt'), 'rejected entry absent');
    ok(!-e File::Spec->catfile($extraction, 'entry-2.txt'), 'subsequent entry absent');
};

subtest 'invalid policy fails without input reads' => sub {
    my $path = archive(1);
    for my $invalid (undef, -1, 1.5, 'invalid', []) {
        local $Archive::Tar::MAX_FILE_SIZE = $invalid;
        my $handle = CountingHandle->new($path, 'r') or die $!;
        local @CountingHandle::reads;
        my $tar = Archive::Tar->new;
        ok(!$tar->read($handle), 'invalid limit rejected');
        like($tar->error, qr/Invalid MAX_FILE_SIZE/, 'configuration error exposed');
        is_deeply(\@CountingHandle::reads, [], 'no input read');
        $handle->close;
    }
};

done_testing;
