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
            ? date('d/m/Y H:i:s', filemtime($path))
            : 'Unavailable',
    ]);

})->middleware('auth')->name('lab.infrastructure');
