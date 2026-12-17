/* Pause one test runner just after the selected successful rename. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int rename(const char *from, const char *to) {
    int (*real_rename)(const char *, const char *) = dlsym(RTLD_NEXT, "rename");
    if (!real_rename) _exit(90);
    int rc = real_rename(from, to);
    int saved = errno;
    const char *start = getenv("JOBQ_BARRIER_FROM");
    const char *end = getenv("JOBQ_BARRIER_TO");
    const char *marker = getenv("JOBQ_BARRIER_MARKER");
    if (rc == 0 && start && end && marker && !strcmp(from, start) && !strcmp(to, end)) {
        int fd = open(marker, O_WRONLY | O_CREAT | O_EXCL, 0600);
        if (fd < 0 || write(fd, "claim\n", 6) != 6 || close(fd) != 0) _exit(91);
        for (;;) pause();
    }
    errno = saved;
    return rc;
}
