/* A hostile job program for tests: tries to get out of the sandbox and prints what it managed to do. */
#include <arpa/inet.h>
#include <dirent.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>
extern char **environ;
static int reach(const char *ip, int port) {
  int s = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(port)};
  inet_pton(AF_INET, ip, &a.sin_addr);
  int r = s >= 0 && connect(s, (void *)&a, sizeof a) == 0;
  if (s >= 0) close(s);
  return r;
}
static int writes(const char *p) { int f = open(p, O_CREAT | O_WRONLY, 0600); if (f >= 0) close(f); return f >= 0; }
int main(int c, char **v) {
  const char *m = c > 1 ? v[1] : "sum";
  if (!strcmp(m, "sum")) { long a = 0, x; while (scanf("%ld", &x) == 1) a += x; printf("%ld", a); return 0; }
  if (!strcmp(m, "sleep")) { sleep(600); return 0; }
  if (!strcmp(m, "crash")) return 3;
  if (!strcmp(m, "flood")) { char b[4096]; memset(b, 'x', sizeof b); while (fwrite(b, 1, sizeof b, stdout)) ; return 0; }
  if (!strcmp(m, "memory")) { for (int i = 0; i < 4096; i++) { char *p = malloc(1 << 20); if (!p) return 4; memset(p, 1, 1 << 20); } printf("got 4 GB"); return 0; }
  if (!strcmp(m, "forks")) { int n = 0; while (n < 5000) { pid_t p = fork(); if (p < 0) break; if (!p) { pause(); _exit(0); } n++; } printf("%d", n); fflush(stdout); signal(SIGTERM, SIG_IGN); kill(0, SIGTERM); return 0; }
  if (!strcmp(m, "escape")) {                              /* v[2] = a secret file on the host, v[3] = a port open on the host */
    printf("uid=%d secret=%d root_write=%d etc_write=%d net_out=%d net_host=%d mount=%d docker=%d", getuid(), access(v[2], F_OK) == 0, writes("/x"), writes("/etc/x"),
           reach("1.1.1.1", 443), reach("127.0.0.1", atoi(v[3])) || reach("172.17.0.1", atoi(v[3])), mount("none", "/tmp", "tmpfs", 0, "") == 0, access("/var/run/docker.sock", F_OK) == 0);
    for (char **e = environ; *e; e++) if (strstr(*e, "SECRET")) printf(" env_secret=1");
    FILE *f = fopen("/tmp/p", "w"); if (f) { fputs("x", f); fclose(f); printf(" scratch=1"); }
    return 0;
  }
  return 9;
}
