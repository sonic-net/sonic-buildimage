/*
 * Copyright (C) 2026 Nexthop Systems Inc.
 * SPDX-License-Identifier: Apache-2.0
 *
 */

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <syslog.h>
#include <unistd.h>

#include "nh_mdio_access.h"

#define MDIO_SYSFS_DIR  "/sys/class/mdio_bus"
#define MDIO_SYSFS_PATH MDIO_SYSFS_DIR "/pci-mdio-%u/mdio_access"
#define RESP_BUF_SIZE 128
#define CMD_BUF_SIZE 64

#define MDIO_MAX_BUSES 16

static int bus_fds[MDIO_MAX_BUSES] = { [0 ... MDIO_MAX_BUSES - 1] = -1 };
static pthread_mutex_t bus_locks[MDIO_MAX_BUSES] = {
    [0 ... MDIO_MAX_BUSES - 1] = PTHREAD_MUTEX_INITIALIZER
};

static int bus_open(uint16_t mdio_bus)
{
    char sysfs_path[256];

    snprintf(sysfs_path, sizeof(sysfs_path), MDIO_SYSFS_PATH, mdio_bus);
    bus_fds[mdio_bus] = open(sysfs_path, O_RDWR | O_CLOEXEC);
    if (bus_fds[mdio_bus] < 0) {
        syslog(LOG_ERR, "MDIO: failed to open %s: %s", sysfs_path, strerror(errno));
    }

    return bus_fds[mdio_bus];
}

/* Agera2 reads a register at a time, so an open per access was measurable. */
static void __attribute__((constructor)) bus_fds_open(void)
{
    struct dirent *ent;
    unsigned int bus;
    int opened = 0;
    DIR *dir;

    dir = opendir(MDIO_SYSFS_DIR);
    if (!dir) {
        syslog(LOG_ERR, "MDIO: failed to open %s: %s", MDIO_SYSFS_DIR, strerror(errno));
        return;
    }

    while ((ent = readdir(dir)) != NULL) {
        if (sscanf(ent->d_name, "pci-mdio-%u", &bus) != 1 || bus >= MDIO_MAX_BUSES) {
            continue;
        }
        if (bus_open((uint16_t)bus) >= 0) {
            opened++;
        }
    }

    closedir(dir);

    if (opened != MDIO_MAX_BUSES) {
        syslog(LOG_ERR, "MDIO: opened %d of the %d FPGA MDIO buses",
               opened, MDIO_MAX_BUSES);
        return;
    }

    syslog(LOG_NOTICE, "MDIO: opened %d FPGA MDIO buses", opened);
}

/* Retries a bus that was not present when the library loaded. */
static int bus_fd(uint16_t mdio_bus)
{
    if (bus_fds[mdio_bus] < 0) {
        return bus_open(mdio_bus);
    }

    return bus_fds[mdio_bus];
}

static int bus_reopen(uint16_t mdio_bus)
{
    close(bus_fds[mdio_bus]);
    bus_fds[mdio_bus] = -1;

    if (bus_open(mdio_bus) < 0) {
        return -1;
    }

    syslog(LOG_NOTICE, "MDIO: reopened bus %u after its sysfs node was recreated", mdio_bus);

    return bus_fds[mdio_bus];
}

static ssize_t bus_command(uint16_t mdio_bus, int *fd, const char *cmd, size_t len)
{
    ssize_t n = pwrite(*fd, cmd, len, 0);

    if (n < 0 && errno == ENODEV) {
        *fd = bus_reopen(mdio_bus);
        if (*fd < 0) {
            errno = ENODEV;
            return -1;
        }
        n = pwrite(*fd, cmd, len, 0);
    }

    return n;
}

nh_mdio_status_t mdio_read(uint64_t ctx, uint32_t device_addr,
                           uint32_t reg_addr, uint32_t number_of_registers, uint32_t *data)
{
    nh_mdio_status_t status = NH_MDIO_STATUS_FAILURE;
    char cmd[CMD_BUF_SIZE];
    char buf[RESP_BUF_SIZE];
    uint32_t ctx_mdio_addr;
    uint16_t mdio_bus;
    uint32_t i;
    int fd, len;
    ssize_t n;

    (void)device_addr;

    if (!data || number_of_registers == 0) {
        syslog(LOG_ERR, "MDIO_READ: invalid parameter");
        return NH_MDIO_STATUS_INVALID_PARAMETER;
    }

    /* The MDIO address comes from ctx; device_addr from the caller is not used. */
    ctx_mdio_addr = (ctx >> 16) & 0xFFFF;
    mdio_bus = (uint16_t)(ctx & 0xFFFF);

    if (mdio_bus >= MDIO_MAX_BUSES) {
        syslog(LOG_ERR, "MDIO_READ: bus %u exceeds the %u supported buses",
               mdio_bus, MDIO_MAX_BUSES);
        return NH_MDIO_STATUS_INVALID_PARAMETER;
    }

    pthread_mutex_lock(&bus_locks[mdio_bus]);

    fd = bus_fd(mdio_bus);
    if (fd < 0) {
        goto out;
    }

    for (i = 0; i < number_of_registers; i++) {
        len = snprintf(cmd, sizeof(cmd), "read 0x%x 0x%x\n", ctx_mdio_addr, reg_addr + i);

        n = bus_command(mdio_bus, &fd, cmd, (size_t)len);
        if (n != len) {
            syslog(LOG_ERR, "MDIO_READ: transaction rejected for reg=0x%x: %s",
                   reg_addr + i, strerror(errno));
            goto out;
        }

        n = pread(fd, buf, sizeof(buf) - 1, 0);
        if (n <= 0) {
            syslog(LOG_ERR, "MDIO_READ: failed to read response for reg=0x%x: %s",
                   reg_addr + i, strerror(errno));
            goto out;
        }
        buf[n] = '\0';

        if (sscanf(buf, "0x%x", &data[i]) != 1) {
            syslog(LOG_ERR, "MDIO_READ: failed to parse response: '%s'", buf);
            goto out;
        }
    }

    status = NH_MDIO_STATUS_SUCCESS;

out:
    pthread_mutex_unlock(&bus_locks[mdio_bus]);

    return status;
}

nh_mdio_status_t mdio_write(uint64_t ctx, uint32_t device_addr,
                            uint32_t reg_addr, uint32_t number_of_registers, const uint32_t *data)
{
    nh_mdio_status_t status = NH_MDIO_STATUS_FAILURE;
    char cmd[CMD_BUF_SIZE];
    uint32_t ctx_mdio_addr;
    uint16_t mdio_bus;
    uint32_t i;
    int fd, len;
    ssize_t n;

    (void)device_addr;

    if (!data || number_of_registers == 0) {
        syslog(LOG_ERR, "MDIO_WRITE: invalid parameter");
        return NH_MDIO_STATUS_INVALID_PARAMETER;
    }

    /* The MDIO address comes from ctx; device_addr from the caller is not used. */
    ctx_mdio_addr = (ctx >> 16) & 0xFFFF;
    mdio_bus = (uint16_t)(ctx & 0xFFFF);

    if (mdio_bus >= MDIO_MAX_BUSES) {
        syslog(LOG_ERR, "MDIO_WRITE: bus %u exceeds the %u supported buses",
               mdio_bus, MDIO_MAX_BUSES);
        return NH_MDIO_STATUS_INVALID_PARAMETER;
    }

    pthread_mutex_lock(&bus_locks[mdio_bus]);

    fd = bus_fd(mdio_bus);
    if (fd < 0) {
        goto out;
    }

    for (i = 0; i < number_of_registers; i++) {
        len = snprintf(cmd, sizeof(cmd), "write 0x%x 0x%x 0x%x\n",
                       ctx_mdio_addr, reg_addr + i, data[i]);

        n = bus_command(mdio_bus, &fd, cmd, (size_t)len);
        if (n != len) {
            syslog(LOG_ERR, "MDIO_WRITE: transaction rejected for reg=0x%x: %s",
                   reg_addr + i, strerror(errno));
            goto out;
        }
    }

    status = NH_MDIO_STATUS_SUCCESS;

out:
    pthread_mutex_unlock(&bus_locks[mdio_bus]);

    return status;
}
