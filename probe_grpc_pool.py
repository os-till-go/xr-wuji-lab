"""Reproduce a reconnect window using only an ephemeral loopback echo service."""
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import time

import grpc


def ping(channel, timeout=1):
    try:
        reply = channel.unary_unary("/probe/ping")(b"ping", timeout=timeout)
        return "ok" if reply == b"ping" else "unexpected"
    except grpc.RpcError as error:
        return error.code().name


def experiment():
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        address = "127.0.0.1:%d" % reservation.getsockname()[1]
        with grpc.insecure_channel(address) as held:
            initial = ping(held, timeout=5)
            if initial != "UNAVAILABLE":
                raise RuntimeError(f"Closed listener returned {initial}; backoff test inconclusive")
            reservation.close()
            with ThreadPoolExecutor(max_workers=1) as pool:
                server = grpc.server(pool)
                handler = grpc.unary_unary_rpc_method_handler(lambda data, context: data)
                server.add_generic_rpc_handlers((
                    grpc.method_handlers_generic_handler("probe", {"ping": handler}),
                ))
                if not server.add_insecure_port(address):
                    raise RuntimeError("Loopback bind failed")
                server.start()
                try:
                    for delay in (0, 0.2, 1):
                        time.sleep(delay)
                        with grpc.insecure_channel(address) as shared:
                            common = ping(shared)
                        options = (("grpc.use_local_subchannel_pool", 1),)
                        with grpc.insecure_channel(address, options=options) as isolated:
                            yield dict(delay=delay, shared=common, isolated=ping(isolated),
                                       held=ping(held))
                finally:
                    server.stop(0).wait()


if __name__ == "__main__":
    print(json.dumps(dict(grpc=grpc.__version__, samples=list(experiment()))))
