/* Loopback-only systemd/llama-server fixture. No inference or model reads. */
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static void respond(int client, int context_total, int parallel)
{
    char request[4096];
    size_t used = 0;
    do {
        ssize_t count = read(client, request + used, sizeof(request) - 1 - used);
        if (count <= 0)
            return;
        used += (size_t)count;
        request[used] = '\0';
    } while (used < sizeof(request) - 1 && !strstr(request, "\r\n\r\n"));
    char method[8], path[256];
    if (sscanf(request, "%7s %255s", method, path) != 2)
        return;
    FILE *trace = fopen("http-requests", "a");
    if (trace) {
        fprintf(trace, "%s\n", path);
        fclose(trace);
    }
    if (!strcmp(method, "POST") && !strcmp(path, "/v1/chat/completions")) {
        char *headers_end = strstr(request, "\r\n\r\n");
        char *length_field = strstr(request, "Content-Length: ");
        if (!headers_end || !length_field || length_field >= headers_end)
            return;
        size_t bytes = strtoul(length_field + strlen("Content-Length: "), NULL, 10);
        size_t offset = (size_t)(headers_end + 4 - request);
        if (bytes > sizeof(request) - offset - 1)
            return;
        while (used < offset + bytes) {
            ssize_t count = read(client, request + used, offset + bytes - used);
            if (count <= 0)
                return;
            used += (size_t)count;
        }
        request[used] = '\0';
        if (strstr(request + offset, "Registered fixture prompt") && strstr(request + offset, "profile-fixture"))
            dprintf(client, "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
                    "data: {\"choices\":[{\"delta\":{\"content\":\"Registered fixture reply\"},\"finish_reason\":null}]}\n\n"
                    "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n\n");
        return;
    }
    if (strcmp(method, "GET"))
        return;

    const char *status = "200 OK";
    const char *body = "{}";
    char response[768];
    const int busy = access("busy", F_OK) == 0 || (parallel > 1 && access("busy-replacement", F_OK) == 0);
    if (!strcmp(path, "/health"))
        body = "{\"status\":\"ok\"}";
    else if (!strcmp(path, "/props")) {
        const char *model = access("foreign-model", F_OK) == 0 ? "different" : "profile-fixture";
        int context = context_total / parallel;
        char fault[64];
        snprintf(fault, sizeof(fault), "wrong-allocation-%d", parallel);
        if ((parallel > 1 && access("wrong-allocation", F_OK) == 0) || access(fault, F_OK) == 0)
            context += 128;
        snprintf(response, sizeof(response), "{\"model_alias\":\"%s\",\"total_slots\":%d,\"default_generation_settings\":{\"n_ctx\":%d}}",
                 model, parallel, context);
        body = response;
    }
    else if (!strcmp(path, "/v1/models"))
        body = access("foreign-model", F_OK) == 0
            ? "{\"data\":[{\"id\":\"different\"}]}" : "{\"data\":[{\"id\":\"profile-fixture\"}]}";
    else if (!strcmp(path, "/slots") && access("no-slots", F_OK) != 0) {
        if (access("malformed-slots", F_OK) == 0)
            body = "[{\"is_processing\":null,\"state\":0}]";
        else {
            int offset = snprintf(response, sizeof(response), "[");
            for (int slot = 0; slot < parallel; ++slot)
                offset += snprintf(response + offset, sizeof(response) - (size_t)offset, "%s{\"is_processing\":%s}",
                                   slot ? "," : "", busy ? "true" : "false");
            snprintf(response + offset, sizeof(response) - (size_t)offset, "]");
            body = response;
        }
    }
    else
        status = "404 Not Found";
    dprintf(client, "HTTP/1.1 %s\r\nContent-Type: application/json\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n%s",
            status, strlen(body), body);
}

int main(int argc, char **argv)
{
    int port = 0, context_total = 65536, parallel = 1;
    for (int i = 1; i + 1 < argc; ++i) {
        if (!strcmp(argv[i], "--port"))
            port = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--ctx-size"))
            context_total = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--parallel"))
            parallel = atoi(argv[i + 1]);
    }
    if (parallel < 1 || parallel > 16 || context_total < 512)
        return 2;
    signal(SIGPIPE, SIG_IGN);
    int server = socket(AF_INET, SOCK_STREAM, 0);
    const int reuse = 1;
    struct sockaddr_in address = {
        .sin_family = AF_INET, .sin_port = htons((unsigned short)port), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)
    };
    if (server < 0 || port < 1 || setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)) ||
        bind(server, (struct sockaddr *)&address, sizeof(address)) || listen(server, 8))
        return 1;
    puts("ready");
    fflush(stdout);
    for (;;) {
        int client = accept(server, NULL, NULL);
        if (client < 0)
            return 1;
        respond(client, context_total, parallel);
        close(client);
    }
}
