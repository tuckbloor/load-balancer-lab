<?php

namespace App\Http\Middleware;

use App\Support\LabPresence;
use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;
use Throwable;

final class TrackLabPresence
{
    public function handle(
        Request $request,
        Closure $next
    ): Response {
        if (
            $request->is('up') ||
            $request->is('infrastructure/*')
        ) {
            return $next($request);
        }

        $before = $request->user();

        $oldGuest = $request->hasSession()
            ? $request->session()->get('lab_presence_guest')
            : null;

        $response = $next($request);

        try {
            if (
                ! $request->hasSession() ||
                $response->getStatusCode() >= 400
            ) {
                return $response;
            }

            $session = $request->session();
            $user = $request->user();

            if ($request->is('lab-presence/heartbeat')) {
                $saved = $session->get('lab_presence_details');

                if (! is_array($saved)) {
                    return $response;
                }

                $expected = $user
                    ? (string) $user->getAuthIdentifier()
                    : 'guest:'.$session->get('lab_presence_guest');

                if ($saved['id'] !== $expected) {
                    return $response;
                }

                LabPresence::heartbeat(
                    $saved['id'],
                    $saved['name'],
                    $saved['host'],
                    $saved['activity']
                );

                return $response;
            }

            $host = (string) (gethostname() ?: 'Unknown');

            if ($user !== null) {
                if (is_string($oldGuest)) {
                    LabPresence::forget('guest:'.$oldGuest);
                }

                $session->forget('lab_presence_guest');

                $id = (string) $user->getAuthIdentifier();
                $name = (string) ($user->name ?? '');
            } else {
                if ($before !== null) {
                    LabPresence::forget(
                        (string) $before->getAuthIdentifier()
                    );
                }

                $guest = $session->get('lab_presence_guest');

                if (
                    ! is_string($guest) ||
                    ! preg_match('/^[a-f0-9]{32}$/D', $guest)
                ) {
                    $guest = bin2hex(random_bytes(16));
                    $session->put('lab_presence_guest', $guest);
                }

                $agent = strtolower(
                    (string) $request->userAgent()
                );

                $browser = match (true) {
                    str_contains($agent, 'edg/') => 'Edge',
                    str_contains($agent, 'firefox/') => 'Firefox',
                    str_contains($agent, 'opr/') => 'Opera',
                    str_contains($agent, 'chrome/') => 'Chrome',
                    str_contains($agent, 'safari/') => 'Safari',
                    default => 'Unknown browser',
                };

                $id = 'guest:'.$guest;

                $name = 'Guest #'
                    .strtoupper(substr($guest, 0, 8))
                    .' ('.$browser.')';
            }

            $session->put('lab_presence_details', [
                'id' => $id,
                'name' => $name,
                'host' => $host,
                'activity' => time(),
            ]);

            LabPresence::track($id, $name, $host);

        } catch (Throwable) {
            // Monitoring must not interrupt normal requests.
        }

        return $response;
    }
}
