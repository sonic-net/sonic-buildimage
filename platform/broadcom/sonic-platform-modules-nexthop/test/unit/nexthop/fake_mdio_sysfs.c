/*
 * LD_PRELOAD stand-in for /sys/class/mdio_bus/pci-mdio-<n>/mdio_access,
 * used by test_nh_mdio_access.py. Like the FPGA MDIO driver, it keeps one
 * last read value per bus, and a recreated bus fails old fds with ENODEV.
 */

#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define FAKE_BUSES 16
#define FAKE_FDS 1024
#define FAKE_REGS 256
#define FAKE_TEXT 64

struct fake_reg {
    int bus;
    unsigned int addr;
    unsigned int reg;
    unsigned int val;
};

static pthread_mutex_t fake_lock = PTHREAD_MUTEX_INITIALIZER;
static struct fake_reg regs[FAKE_REGS];
static int nregs;
static char last_reply[FAKE_BUSES][FAKE_TEXT];
static char forced_reply[FAKE_BUSES][FAKE_TEXT];
static char last_cmd[FAKE_BUSES][FAKE_TEXT];
static int bus_gen[FAKE_BUSES];
static int bus_opens[FAKE_BUSES];
static int fd_bus[FAKE_FDS];
static int fd_gen[FAKE_FDS];
static unsigned int command_delay_us;

static int path_bus(const char *path)
{
    unsigned int bus;
    char tail[FAKE_TEXT];

    if (sscanf(path, "/sys/class/mdio_bus/pci-mdio-%u/%63s", &bus, tail) != 2 ||
        strcmp(tail, "mdio_access") != 0 || bus >= FAKE_BUSES) {
        return -1;
    }
    return (int)bus;
}

static int fake_bus_of(int fd)
{
    return (fd >= 0 && fd < FAKE_FDS) ? fd_bus[fd] - 1 : -1;
}

static struct fake_reg *find_reg(int bus, unsigned int addr, unsigned int reg, int create)
{
    int i;

    for (i = 0; i < nregs; i++) {
        if (regs[i].bus == bus && regs[i].addr == addr && regs[i].reg == reg) {
            return &regs[i];
        }
    }
    if (!create || nregs == FAKE_REGS) {
        return NULL;
    }
    regs[nregs] = (struct fake_reg){ bus, addr, reg, 0 };
    return &regs[nregs++];
}

void fake_set_reg(int bus, unsigned int addr, unsigned int reg, unsigned int val)
{
    pthread_mutex_lock(&fake_lock);
    find_reg(bus, addr, reg, 1)->val = val;
    pthread_mutex_unlock(&fake_lock);
}

unsigned int fake_get_reg(int bus, unsigned int addr, unsigned int reg)
{
    struct fake_reg *r;
    unsigned int val;

    pthread_mutex_lock(&fake_lock);
    r = find_reg(bus, addr, reg, 0);
    val = r ? r->val : 0xffffffffu;
    pthread_mutex_unlock(&fake_lock);
    return val;
}

void fake_force_reply(int bus, const char *text)
{
    pthread_mutex_lock(&fake_lock);
    snprintf(forced_reply[bus], FAKE_TEXT, "%s", text);
    pthread_mutex_unlock(&fake_lock);
}

const char *fake_last_cmd(int bus)
{
    return last_cmd[bus];
}

int fake_opens(int bus)
{
    return bus_opens[bus];
}

void fake_recreate_bus(int bus)
{
    __sync_fetch_and_add(&bus_gen[bus], 1);
}

void fake_set_command_delay_us(unsigned int us)
{
    command_delay_us = us;
}

static int fake_open(const char *path, int flags, mode_t mode, const char *real_name)
{
    int (*real_open)(const char *, int, ...) = dlsym(RTLD_NEXT, real_name);
    int bus = path_bus(path);
    int fd;

    if (bus < 0) {
        return real_open(path, flags, mode);
    }
    fd = real_open("/dev/null", O_RDWR | O_CLOEXEC);
    if (fd >= 0 && fd < FAKE_FDS) {
        fd_bus[fd] = bus + 1;
        fd_gen[fd] = bus_gen[bus];
        __sync_fetch_and_add(&bus_opens[bus], 1);
    }
    return fd;
}

int open(const char *path, int flags, ...)
{
    va_list ap;
    mode_t mode;

    va_start(ap, flags);
    mode = (flags & O_CREAT) ? va_arg(ap, mode_t) : 0;
    va_end(ap);
    return fake_open(path, flags, mode, "open");
}

int open64(const char *path, int flags, ...)
{
    va_list ap;
    mode_t mode;

    va_start(ap, flags);
    mode = (flags & O_CREAT) ? va_arg(ap, mode_t) : 0;
    va_end(ap);
    return fake_open(path, flags, mode, "open64");
}

int close(int fd)
{
    int (*real_close)(int) = dlsym(RTLD_NEXT, "close");

    if (fd >= 0 && fd < FAKE_FDS) {
        fd_bus[fd] = 0;
    }
    return real_close(fd);
}

ssize_t pwrite(int fd, const void *buf, size_t count, off_t offset)
{
    ssize_t (*real_pwrite)(int, const void *, size_t, off_t) = dlsym(RTLD_NEXT, "pwrite");
    int bus = fake_bus_of(fd);
    char cmd[FAKE_TEXT];
    unsigned int addr, reg, val;
    struct fake_reg *r;

    if (bus < 0) {
        return real_pwrite(fd, buf, count, offset);
    }
    if (fd_gen[fd] != bus_gen[bus]) {
        errno = ENODEV;
        return -1;
    }

    snprintf(cmd, sizeof(cmd), "%.*s", (int)count, (const char *)buf);

    pthread_mutex_lock(&fake_lock);
    snprintf(last_cmd[bus], FAKE_TEXT, "%s", cmd);
    if (sscanf(cmd, "read 0x%x 0x%x", &addr, &reg) == 2) {
        r = find_reg(bus, addr, reg, 0);
        if (forced_reply[bus][0]) {
            snprintf(last_reply[bus], FAKE_TEXT, "%s", forced_reply[bus]);
        } else {
            snprintf(last_reply[bus], FAKE_TEXT, "0x%x\n", r ? r->val : 0xffffu);
        }
    } else if (sscanf(cmd, "write 0x%x 0x%x 0x%x", &addr, &reg, &val) == 3) {
        find_reg(bus, addr, reg, 1)->val = val;
    } else {
        pthread_mutex_unlock(&fake_lock);
        errno = EINVAL;
        return -1;
    }
    pthread_mutex_unlock(&fake_lock);

    if (command_delay_us) {
        usleep(command_delay_us);
    }
    return (ssize_t)count;
}

ssize_t pread(int fd, void *buf, size_t count, off_t offset)
{
    ssize_t (*real_pread)(int, void *, size_t, off_t) = dlsym(RTLD_NEXT, "pread");
    int bus = fake_bus_of(fd);
    int n;

    if (bus < 0) {
        return real_pread(fd, buf, count, offset);
    }
    if (fd_gen[fd] != bus_gen[bus]) {
        errno = ENODEV;
        return -1;
    }

    pthread_mutex_lock(&fake_lock);
    n = snprintf(buf, count, "%s", last_reply[bus]);
    pthread_mutex_unlock(&fake_lock);
    return n < (int)count ? n : (ssize_t)count - 1;
}

ssize_t pwrite64(int fd, const void *buf, size_t count, off_t offset)
{
    return pwrite(fd, buf, count, offset);
}

ssize_t pread64(int fd, void *buf, size_t count, off_t offset)
{
    return pread(fd, buf, count, offset);
}
