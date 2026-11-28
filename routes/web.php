<?php

use Illuminate\Support\Facades\Route;

Route::inertia('/', 'Welcome')->name('home');

Route::middleware(['auth', 'verified'])->group(function () {
    Route::get('dashboard', function () {
    // Control Centre authorised landing page
    $email = config('lab.monitor_email');
    if (is_string($email) && $email !== '' && strcasecmp((string) request()->user()?->email, $email) === 0) {
        return redirect()->route('lab.infrastructure');
    }
    return \Inertia\Inertia::render('Dashboard');
})->name('dashboard');
});

require __DIR__.'/settings.php';

require __DIR__.'/lab-infrastructure.php';
