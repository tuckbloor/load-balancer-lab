<?php

use Illuminate\Support\Facades\Route;
use Inertia\Inertia;

Route::get('/infrastructure', function () {

    $allowed = config('lab.monitor_email');

    abort_unless(
        is_string($allowed)
        && $allowed !== ''
        && hash_equals(
            strtolower($allowed),
            strtolower((string) request()->user()->email)
        ),
        403
    );

    $path = '/var/run/lab-monitor/status.txt';

    return Inertia::render('Infrastructure/Index', [
        'status' => is_readable($path)
            ? file_get_contents($path)
            : 'Monitoring snapshot unavailable.',

        'generated' => is_readable($path)
            ? (filemtime($path) !== false ? date('d/m/Y H:i:s', (int) filemtime($path)) : 'Unavailable')
            : 'Unavailable',
    ]);

})->middleware('auth')->name('lab.infrastructure');

Route::get('/infrastructure/status', function () {
    $allowedEmail = config('lab.monitor_email');

    abort_unless(
        is_string($allowedEmail)
        && $allowedEmail !== ''
        && strcasecmp((string) auth()->user()?->email, $allowedEmail) === 0,
        403
    );

    $path = '/run/lab-dashboard/status.json';

    abort_unless(is_readable($path), 503);

    $data = json_decode(
        (string) file_get_contents($path),
        true,
        flags: JSON_THROW_ON_ERROR
    );

    return response()->json($data)
        ->header('Cache-Control', 'no-store, private');
})->middleware('auth')->name('infrastructure.status');
