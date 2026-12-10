 /* COPYRIGHT NOTICE OF MONITOR.C
 * $Id$
 *
 * @brief Simple program to read/write from/to any location in memory.
 *
 * @Author Crt Valentincic <crt.valentincic@redpitaya.com>
 *
 * (c) Red Pitaya  http://www.redpitaya.com
 *
 * This part of code is written in C programming language.
 * Please visit http://en.wikipedia.org/wiki/C_(programming_language)
 * for more details on the language used herein.
 */
/*
###############################################################################
#    pyrplockbox - DSP servo controller for quantum optics with the RedPitaya
#    Copyright (C) 2014-2016  Leonhard Neuhaus  (neuhaus@spectro.jussieu.fr)
#
#    This program is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with this program.  If not, see <http://www.gnu.org/licenses/>.
###############################################################################
 */

/*
Communication protocol for the data server:

The program is launched on the redpitaya with

./monitor-server PORT-NUMBER, where the default port number is 2222.

We allow for bidirectional data transfer. The client (python program) connects to the server, which in return accepts the connection.
The client sends 8 bytes of data:
Byte 1 is interpreted as a character: 'r' for read and 'w' for write, and 'c' for close. All other messages are ignored.
Byte 2 is reserved.
Bytes 3+4 are interpreted as unsigned int. This number n is the amount of 4-byte-units to be read or written. Maximum is 2^16.
Bytes 5-8 are the start address to be written to.

If the command is read, the server will then send the requested 4*n bytes to the client.
If the command is write, the server will wait for 4*n bytes of data from the server and write them to the designated FPGA address space.
If the command is close, or if the connection is broken, the server program will terminate.

After this, the server will wait for the next command.
*/

/*
Implementation notes:

The FPGA register space 0x40000000-0x40800000 is mapped once at start up,
instead of opening /dev/mem and calling mmap/munmap for every request as the
original command line tool monitor.c does. Requests outside of this window
(or every request, if the window cannot be mapped) still use a temporary
mapping that covers exactly the requested range.

The server serves a single client and terminates when the client closes the
connection or on any error: PyRPL restarts it through ssh in that case.

Do not print messages containing "sh" on startup: PyRPL detects a binary that
cannot be executed by looking for "sh" in the shell output.
*/

#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

#define WINDOW_BASE 0x40000000UL
#define WINDOW_SIZE 0x00800000UL /* allowed address space: 0x40000000 to 0x40800000 */
#define PAGE_OFFSET_MASK 0xFFFUL
#define MAX_LENGTH 65535
#define HEADER_LENGTH 8

/* FPGA register window, mapped once */
static volatile uint32_t *window = NULL;
static int mem_fd = -1;

/* sockets are globally defined for error handling */
static int sockfd = -1;
static int newsockfd = -1;

/* header followed by up to MAX_LENGTH words, sent back in one piece */
static uint8_t data_buffer[HEADER_LENGTH + 4 * MAX_LENGTH] __attribute__((aligned(4)));

static void error(const char *msg)
{
    perror(msg);
    if (newsockfd >= 0)
        close(newsockfd);
    if (sockfd >= 0)
        close(sockfd);
    exit(-1);
}

static void open_window(void)
{
    mem_fd = open("/dev/mem", O_RDWR | O_SYNC);
    if (mem_fd < 0)
        error("ERROR opening /dev/mem");
    void *base = mmap(NULL, WINDOW_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, mem_fd, WINDOW_BASE);
    if (base == MAP_FAILED) {
        perror("WARNING register window not mapped, using one mapping per request");
        return;
    }
    window = (volatile uint32_t *)base;
}

/* Returns a pointer to the registers [address, address + 4 * length). If the
 * range is not inside the window, a temporary mapping is created and returned
 * in *temp / *temp_size, to be released with release_registers. */
static volatile uint32_t *map_registers(uint32_t address, uint32_t length, void **temp,
                                        size_t *temp_size)
{
    uint64_t end = (uint64_t)address + 4ULL * length;
    *temp = NULL;
    *temp_size = 0;
    if (window != NULL && address >= WINDOW_BASE && end <= WINDOW_BASE + WINDOW_SIZE)
        return window + (address - WINDOW_BASE) / 4;

    uint32_t page = address & ~PAGE_OFFSET_MASK;
    size_t size = (size_t)(end - page);
    void *base = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, mem_fd, page);
    if (base == MAP_FAILED)
        error("ERROR mapping registers");
    *temp = base;
    *temp_size = size;
    return (volatile uint32_t *)((uint8_t *)base + (address - page));
}

static void release_registers(void *temp, size_t temp_size)
{
    if (temp != NULL && munmap(temp, temp_size) != 0)
        error("ERROR unmapping registers");
}

/* registers are read and written one 32 bit word at a time */
static void read_values(uint32_t address, uint32_t *values, uint32_t length)
{
    void *temp;
    size_t temp_size;
    volatile uint32_t *registers = map_registers(address, length, &temp, &temp_size);
    for (uint32_t i = 0; i < length; i++)
        values[i] = registers[i];
    release_registers(temp, temp_size);
}

static void write_values(uint32_t address, const uint32_t *values, uint32_t length)
{
    void *temp;
    size_t temp_size;
    volatile uint32_t *registers = map_registers(address, length, &temp, &temp_size);
    for (uint32_t i = 0; i < length; i++)
        registers[i] = values[i];
    release_registers(temp, temp_size);
}

/* complete transfers, robust to partial send/recv and to signals */
static void recv_all(void *buffer, size_t length)
{
    uint8_t *p = buffer;
    while (length > 0) {
        ssize_t n = recv(newsockfd, p, length, 0);
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0)
            error("ERROR reading from socket");
        if (n == 0)
            error("ERROR connection closed by client");
        p += n;
        length -= n;
    }
}

static void send_all(const void *buffer, size_t length)
{
    const uint8_t *p = buffer;
    while (length > 0) {
        ssize_t n = send(newsockfd, p, length, 0);
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0)
            error("ERROR writing to socket");
        p += n;
        length -= n;
    }
}

int main(int argc, char *argv[])
{
    struct sockaddr_in serv_addr, cli_addr;
    socklen_t clilen = sizeof(cli_addr);
    int enable = 1;
    uint8_t *header = data_buffer;
    uint32_t *rw_buffer = (uint32_t *)(data_buffer + HEADER_LENGTH);

    if (argc < 2) {
        fprintf(stderr, "ERROR, no port provided\n");
        exit(1);
    }
    signal(SIGPIPE, SIG_IGN); /* a broken connection is reported by send */

    sockfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sockfd < 0)
        error("ERROR opening socket");
    if (setsockopt(sockfd, SOL_SOCKET, SO_REUSEADDR, &enable, sizeof(int)) < 0)
        error("setsockopt(SO_REUSEADDR) failed");
    memset(&serv_addr, 0, sizeof(serv_addr));
    serv_addr.sin_family = AF_INET;
    serv_addr.sin_addr.s_addr = INADDR_ANY;
    serv_addr.sin_port = htons(atoi(argv[1]));
    if (bind(sockfd, (struct sockaddr *)&serv_addr, sizeof(serv_addr)) < 0)
        error("ERROR on binding");
    listen(sockfd, 5);

    open_window();

    newsockfd = accept(sockfd, (struct sockaddr *)&cli_addr, &clilen);
    if (newsockfd < 0)
        error("ERROR on accept");
    printf("Incoming client connection accepted!");
    fflush(stdout);
    /* replies are small or end with a small segment: never wait for the
     * delayed ACK of the client before sending them (Nagle's algorithm) */
    setsockopt(newsockfd, IPPROTO_TCP, TCP_NODELAY, &enable, sizeof(int));

    /* service loop */
    for (;;) {
        recv_all(header, HEADER_LENGTH);
        uint32_t data_length = header[2] | ((uint32_t)header[3] << 8);
        uint32_t address = header[4] | ((uint32_t)header[5] << 8) | ((uint32_t)header[6] << 16) |
                           ((uint32_t)header[7] << 24);

        if (header[0] == 'c')
            break; /* close program */
        if (data_length == 0)
            continue;
        if (header[0] == 'r') { /* read from FPGA, reply header + data */
            read_values(address, rw_buffer, data_length);
            send_all(data_buffer, HEADER_LENGTH + 4 * data_length);
        } else if (header[0] == 'w') { /* write to FPGA, reply header */
            recv_all(rw_buffer, 4 * data_length);
            write_values(address, rw_buffer, data_length);
            send_all(header, HEADER_LENGTH);
        } else {
            /* if an unknown control sequence is received, terminate for security reasons */
            error("ERROR unknown control character - server and client out of sync");
        }
    }

    close(newsockfd);
    close(sockfd);
    return 0;
}
