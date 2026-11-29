<?php

namespace App\Support;

use Illuminate\Redis\Connections\Connection;
use Illuminate\Redis\Connections\PhpRedisConnection;
use Illuminate\Support\Facades\Redis;
use Throwable;

final class LabPresence
{
    private const KEYS = ['{lab-presence}:seen', '{lab-presence}:hosts', '{lab-presence}:names', '{lab-presence}:activity'];

    private const WINDOW = 30;

    public static function track(string $id, string $name, string $host): void
    {
        if ($id === '') {
            return;
        }
        self::evaluate(<<<'LUA'
local now = tonumber(redis.call('TIME')[1])
local expired = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', now - tonumber(ARGV[4]))
for _, id in ipairs(expired) do
    redis.call('ZREM', KEYS[1], id)
    redis.call('HDEL', KEYS[2], id)
    redis.call('HDEL', KEYS[3], id)
    redis.call('HDEL', KEYS[4], id)
end
redis.call('ZADD', KEYS[1], now, ARGV[1])
redis.call('HSET', KEYS[2], ARGV[1], ARGV[3])
redis.call('HSET', KEYS[3], ARGV[1], ARGV[2])
redis.call('HSET', KEYS[4], ARGV[1], now)
for _, key in ipairs(KEYS) do redis.call('EXPIRE', key, 86400) end
return 1
LUA, 4, ...[...self::KEYS, $id, mb_substr($name, 0, 120), $host, (string) self::WINDOW]);
    }

    public static function heartbeat(
        string $id,
        string $name,
        string $host,
        int $activity
    ): void {
        self::evaluate(<<<'LUA'
local now = tonumber(redis.call('TIME')[1])

redis.call('ZADD', KEYS[1], now, ARGV[1])
redis.call('HSETNX', KEYS[2], ARGV[1], ARGV[3])
redis.call('HSETNX', KEYS[3], ARGV[1], ARGV[2])
redis.call('HSETNX', KEYS[4], ARGV[1], ARGV[4])

for _, key in ipairs(KEYS) do
    redis.call('EXPIRE', key, 86400)
end

return 1
LUA, 4, ...[...self::KEYS, $id, $name, $host, (string) $activity]);
    }

    public static function forget(string $id): void
    {
        self::evaluate(<<<'LUA'
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('HDEL', KEYS[2], ARGV[1])
redis.call('HDEL', KEYS[3], ARGV[1])
redis.call('HDEL', KEYS[4], ARGV[1])
return 1
LUA, 4, ...[...self::KEYS, $id]);
    }

    /**
     * @param  array<array-key, mixed>  $containers
     * @return array<string, mixed>
     */
    public static function snapshot(array $containers): array
    {
        $result = ['available' => false, 'window_seconds' => self::WINDOW, 'total' => null, 'by_server' => [], 'users' => []];
        try {
            $rows = self::evaluate(<<<'LUA'
local now = tonumber(redis.call('TIME')[1])
local expired = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', now - tonumber(ARGV[1]))
for _, id in ipairs(expired) do
    redis.call('ZREM', KEYS[1], id)
    redis.call('HDEL', KEYS[2], id)
    redis.call('HDEL', KEYS[3], id)
    redis.call('HDEL', KEYS[4], id)
end
local ids = redis.call('ZREVRANGE', KEYS[1], 0, -1, 'WITHSCORES')
local rows = {}
for i = 1, #ids, 2 do
    local id = ids[i]
    table.insert(rows, {id, redis.call('HGET', KEYS[2], id) or '', redis.call('HGET', KEYS[3], id) or '', redis.call('HGET', KEYS[4], id) or ids[i+1]})
end
return rows
LUA, 4, ...[...self::KEYS, (string) self::WINDOW]);
            if (! is_array($rows)) {
                return $result;
            }
            $hosts = [];
            $counts = ['lab-php-01' => 0, 'lab-php-02' => 0, 'lab-php-03' => 0, 'lab-php-04' => 0, 'Unknown' => 0];
            foreach ($containers as $container) {
                $name = $container['name'] ?? '';
                if (preg_match('/^lab-php-0[1-4]$/D', $name) && ! empty($container['hostname'])) {
                    $hosts[(string) $container['hostname']] = $name;
                }
            }
            $users = [];
            foreach ($rows as $row) {
                if (! is_array($row) || count($row) !== 4) {
                    continue;
                }
                [$id, $host, $name, $seen] = $row;
                $server = $hosts[(string) $host] ?? 'Unknown';
                $counts[$server]++;
                $users[] = ['id' => (string) $id, 'name' => (string) $name, 'server' => $server, 'last_seen' => gmdate('c', (int) $seen)];
            }

            return ['available' => true, 'window_seconds' => self::WINDOW, 'total' => count($users), 'by_server' => $counts, 'users' => $users];
        } catch (Throwable) {
            return $result;
        }
    }

    private static function redisConnection(): Connection
    {
        return Redis::connection('default');
    }

    private static function evaluate(
        string $script,
        int $numberOfKeys,
        string ...$arguments
    ): mixed {
        $connection = self::redisConnection();

        if ($connection instanceof PhpRedisConnection) {
            return $connection->command(
                'eval',
                [$script, $arguments, $numberOfKeys]
            );
        }

        return $connection->command(
            'eval',
            [$script, $numberOfKeys, ...$arguments]
        );
    }
}
