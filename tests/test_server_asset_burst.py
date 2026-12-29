"""Loopback asset startup burst, without a user store or external network."""
import concurrent.futures
import http.client
from pathlib import Path
import socket
import threading
from types import SimpleNamespace
import unittest

from server import LocalServer


class StaticAssetBurstTests(unittest.TestCase):
    def test_initial_scripts_survive_a_delayed_accept_loop(self):
        static=(Path(__file__).resolve().parents[1]/'static').resolve()
        server=LocalServer(0,SimpleNamespace(static_dir=static))
        clients=[];thread=None
        def connect(_):
            client=None
            try:
                client=socket.create_connection(server.server_address,timeout=3)
                client.sendall((f'GET /app.js HTTP/1.0\r\nHost: 127.0.0.1:{server.server_address[1]}\r\n\r\n').encode('ascii'))
                return client,None
            except OSError as error:
                if client is not None:client.close()
                return None,str(error)
        try:
            # Hold a startup/reload burst in the OS accept queue before serving.
            # This covers Windows' smaller default queue without weakening auth
            # or increasing the number of active request threads.
            with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
                results=list(pool.map(connect,range(16)))
            clients=[client for client,error in results if client is not None]
            self.assertEqual([error for client,error in results if error is not None],[])
            thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.02})
            thread.start()
            expected=(static/'app.js').read_bytes()
            for client in clients:
                response=http.client.HTTPResponse(client)
                response.begin()
                self.assertEqual(response.status,200)
                self.assertEqual(response.read(),expected)
                response.close()
        finally:
            for client in clients:client.close()
            if thread is not None:
                server.shutdown();thread.join(timeout=5)
            server.server_close()


if __name__=='__main__':unittest.main()
