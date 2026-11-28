import asyncio
import os
from collections import Counter

PASSWORD = os.environ["REDIS_PASSWORD"]
SENTINELS = ["sentinel-01", "sentinel-02", "sentinel-03"]
NODES = {"redis", "redis-02", "redis-03"}

master = None
connections = set()

def command(*parts):
    result = f"*{len(parts)}\r\n".encode()
    for part in parts:
        value = str(part).encode()
        result += f"${len(value)}\r\n".encode() + value + b"\r\n"
    return result

async def response(reader):
    line = await reader.readline()

    if not line:
        raise ConnectionError("Redis disconnected")

    prefix = line[:1]
    value = line[1:-2]

    if prefix == b"+":
        return value.decode()

    if prefix == b"-":
        raise RuntimeError("Redis command failed")

    if prefix == b":":
        return int(value)

    if prefix == b"$":
        length = int(value)
        if length < 0:
            return None
        data = await reader.readexactly(length + 2)
        return data[:-2].decode()

    if prefix == b"*":
        count = int(value)
        if count < 0:
            return None
        return [await response(reader) for _ in range(count)]

    raise RuntimeError("Unexpected Redis response")

async def query(host, port, *args):
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port), 2
    )

    try:
        writer.write(command("AUTH", PASSWORD))
        await writer.drain()
        await asyncio.wait_for(response(reader), 2)

        writer.write(command(*args))
        await writer.drain()
        return await asyncio.wait_for(response(reader), 2)

    finally:
        writer.close()

async def sentinel_vote(host):
    try:
        result = await query(
            host, 26379,
            "SENTINEL", "get-master-addr-by-name", "labmaster"
        )
        if result and result[0] in NODES and result[1] == "6379":
            return result[0]
    except Exception:
        pass

    return None

async def elect():
    global master

    while True:
        votes = await asyncio.gather(
            *(sentinel_vote(host) for host in SENTINELS)
        )

        counts = Counter(v for v in votes if v)
        selected = None

        if counts:
            candidate, count = counts.most_common(1)[0]

            if count >= 2:
                try:
                    role = await query(candidate, 6379, "ROLE")
                    if role and role[0] == "master":
                        selected = candidate
                except Exception:
                    pass

        if selected != master:
            master = selected

            for writer in list(connections):
                writer.close()

            print("Selected Redis primary:", master, flush=True)

        await asyncio.sleep(2)

async def pipe(reader, writer):
    while True:
        data = await reader.read(65536)

        if not data:
            break

        writer.write(data)
        await writer.drain()

async def client(reader, writer):
    upstream = None
    tasks = []

    try:
        target = master

        if target is None:
            return

        remote, upstream = await asyncio.wait_for(
            asyncio.open_connection(target, 6379), 3
        )

        if master != target:
            return

        connections.add(writer)
        connections.add(upstream)

        tasks = [
            asyncio.create_task(pipe(reader, upstream)),
            asyncio.create_task(pipe(remote, writer))
        ]

        await asyncio.wait(
            tasks,
            return_when=asyncio.FIRST_COMPLETED
        )

    except Exception:
        pass

    finally:
        for task in tasks:
            task.cancel()

        connections.discard(writer)
        writer.close()

        if upstream is not None:
            connections.discard(upstream)
            upstream.close()

async def main():
    asyncio.create_task(elect())

    server = await asyncio.start_server(
        client, "0.0.0.0", 6379
    )

    async with server:
        await server.serve_forever()

asyncio.run(main())
