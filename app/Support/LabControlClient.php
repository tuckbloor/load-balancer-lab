<?php

namespace App\Support;

use JsonException;

final class LabControlClient
{
    /**
     * @param  array<string, mixed>  $message
     * @return array<string, mixed>
     */
    public static function request(array $message): array
    {
        $directory = storage_path('app/private/lab-dashboard-v23');
        $id = bin2hex(random_bytes(16));
        $request = $directory.'/requests/'.$id.'.json';
        $response = $directory.'/responses/'.$id.'.json';
        $temporary = $request.'.tmp';
        abort_unless(is_dir($directory.'/requests') && is_writable($directory.'/requests'), 503, 'Control request directory is not writable.');
        $payload = json_encode($message, JSON_THROW_ON_ERROR);
        try {
            abort_unless(@file_put_contents($temporary, $payload, LOCK_EX) === strlen($payload), 503, 'Could not write control request.');
            abort_unless(@rename($temporary, $request), 503, 'Could not publish control request.');
            $deadline = microtime(true) + 8;
            while (microtime(true) < $deadline) {
                clearstatcache(true, $response);
                if (is_file($response)) {
                    $raw = @file_get_contents($response);
                    if ($raw !== false) {
                        try {
                            $result = json_decode($raw, true, 512, JSON_THROW_ON_ERROR);
                            abort_unless(is_array($result), 503, 'Invalid control response.');

                            return $result;
                        } catch (JsonException) {
                            abort(503, 'Invalid control response.');
                        }
                    }
                }
                usleep(100000);
            }
            abort(503, 'Host control broker did not reply. Check the Windows Control Centre terminal. An operation may have been accepted; inspect Activity before retrying.');
        } finally {
            @unlink($request);
            @unlink($response);
            @unlink($temporary);
        }
    }
}
