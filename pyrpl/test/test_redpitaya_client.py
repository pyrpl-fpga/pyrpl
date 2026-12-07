"""MonitorClient against a fake monitor server on the loopback interface.

The client must send and receive complete messages even when the network
splits them (issue #343: the 64 kB write of an ASG table failed on some
network setups).
"""

import socket
import threading
import time

import numpy as np
import pytest

from ..redpitaya_client import MonitorClient

ASG_TABLE_ADDRESS = 0x40210000
ASG_TABLE_LENGTH = 2**14


def _recv_exactly(conn, length):
    data = bytearray()
    while len(data) < length:
        chunk = conn.recv(length - len(data))
        if not chunk:
            return None
        data += chunk
    return bytes(data)


class FakeMonitorServer:
    """Speaks the protocol of monitor_server to one client.

    A request is an 8-byte header: the command (b"r", b"w" or b"c"), 0, the
    number of 32-bit words (2 bytes) and the address (4 bytes), little
    endian; a write request is followed by the words. The answer to a read is
    the header followed by the words, the answer to a write is the header.
    A read returns the address of each word.
    """

    def __init__(self, reply_in_pieces=False, close_after_header=False, slow_reader=False):
        self.reply_in_pieces = reply_in_pieces
        self.close_after_header = close_after_header
        self.slow_reader = slow_reader
        self.writes = []
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if slow_reader:  # inherited by the accepted connection
            self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        conn, _ = self.listener.accept()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with conn:
            while True:
                header = _recv_exactly(conn, 8)
                if header is None or header[:1] == b"c" or self.close_after_header:
                    return
                length = header[2] | header[3] << 8
                address = int.from_bytes(header[4:8], "little")
                if header[:1] == b"w":
                    if self.slow_reader:  # let the send buffer of the client fill up
                        time.sleep(0.2)
                    body = _recv_exactly(conn, 4 * length)
                    if body is None:
                        return
                    self.writes.append((address, np.frombuffer(body, dtype="<u4").copy()))
                    self._reply(conn, header)
                else:
                    words = np.arange(address, address + 4 * length, 4, dtype="<u4")
                    self._reply(conn, header + words.tobytes())

    def _reply(self, conn, data):
        if self.reply_in_pieces:
            # the client receives the start of the header first
            for piece in (data[:3], data[3:8], data[8:]):
                if piece:
                    conn.sendall(piece)
                    time.sleep(0.05)
        else:
            conn.sendall(data)

    def close(self):
        self.listener.close()
        self.thread.join(timeout=5)


@pytest.fixture
def make_client():
    servers, clients = [], []

    def make(**server_options):
        server = FakeMonitorServer(**server_options)
        client = MonitorClient(hostname="127.0.0.1", port=server.port, restartserver=None)
        servers.append(server)
        clients.append(client)
        return server, client

    yield make
    for client in clients:
        client.close()
    for server in servers:
        server.close()


def asg_table():
    return np.arange(ASG_TABLE_LENGTH, dtype=np.uint32) * 3


def test_write_of_an_asg_table(make_client):
    server, client = make_client(slow_reader=True)
    # a small send buffer, so that a single send() cannot take the 64 kB
    client.socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    assert client.writes(ASG_TABLE_ADDRESS, asg_table()) is True
    assert len(server.writes) == 1
    address, words = server.writes[0]
    assert address == ASG_TABLE_ADDRESS
    np.testing.assert_array_equal(words, asg_table())


def test_answers_received_in_pieces(make_client):
    server, client = make_client(reply_in_pieces=True)
    assert client.writes(ASG_TABLE_ADDRESS, asg_table()) is True
    np.testing.assert_array_equal(server.writes[0][1], asg_table())
    words = client.reads(ASG_TABLE_ADDRESS, 4)
    np.testing.assert_array_equal(words, ASG_TABLE_ADDRESS + 4 * np.arange(4))


def test_closed_connection_raises(make_client):
    # instead of waiting forever for the rest of the answer
    _, client = make_client(close_after_header=True)
    with pytest.raises(ConnectionError):
        client._reads(ASG_TABLE_ADDRESS, 4)
