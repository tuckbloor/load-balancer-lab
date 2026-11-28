<?php

use Illuminate\Http\Request;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\Route;
use Inertia\Inertia;

$authorize = static function (Request $request): void {
    $email = config('lab.monitor_email');
    abort_unless(is_string($email) && $email !== '' && strcasecmp((string) $request->user()?->email, $email) === 0, 403);
};

$control = static function (array $message): array {
    $socket = @stream_socket_client('unix:///run/lab-dashboard/control.sock', $errno, $errstr, 2);
    abort_if($socket === false, 503, 'Host control service unavailable.');
    try {
        stream_set_timeout($socket, 5);
        $payload = json_encode($message, JSON_THROW_ON_ERROR)."\n";
        abort_unless(fwrite($socket, $payload) === strlen($payload), 503, 'Unable to submit operation.');
        $line = fgets($socket, 131072);
        abort_if($line === false, 503, 'No response from host control service.');
        $result = json_decode($line, true, flags: JSON_THROW_ON_ERROR);
        abort_unless(is_array($result), 503);
        return $result;
    } finally {
        fclose($socket);
    }
};

Route::middleware('auth')->group(function () use ($authorize, $control): void {
    Route::get('/infrastructure', function (Request $request) use ($authorize) {
        $authorize($request);
        return Inertia::render('Infrastructure/Index');
    })->name('lab.infrastructure');

    Route::get('/infrastructure/status', function (Request $request) use ($authorize) {
        $authorize($request);
        $path = '/run/lab-dashboard/status.json';
        abort_unless(is_readable($path), 503);
        return response()->json(json_decode((string) file_get_contents($path), true, flags: JSON_THROW_ON_ERROR))->header('Cache-Control', 'no-store, private');
    })->name('infrastructure.status');

    Route::get('/infrastructure/operations', function (Request $request) use ($authorize, $control) {
        $authorize($request);
        return response()->json($control(['action' => 'status']))->header('Cache-Control', 'no-store, private');
    })->name('infrastructure.operations');

    Route::post('/infrastructure/operations', function (Request $request) use ($authorize, $control) {
        $authorize($request);
        $data = $request->validate([
            'action' => ['required', 'string', 'in:backup,restore-test,app-start,app-stop,app-restart,rolling-restart,lb-start,lb-stop,db-verify,db-restart'],
            'target' => ['nullable', 'string', 'max:8'],
            'confirmation' => ['required', 'string', 'in:CONFIRM'],
            'password' => ['required', 'string', 'max:256'],
        ]);
        $user = $request->user();
        abort_unless($user instanceof \App\Models\User, 403);
        abort_unless(Hash::check($data['password'], (string) $user->getAuthPassword()), 403, 'Password confirmation failed.');
        $result = $control(['action' => $data['action'], 'target' => $data['target'] ?? '', 'actor' => (string) $user->getAuthIdentifier()]);
        return response()->json($result, ($result['accepted'] ?? false) ? 202 : 409)->header('Cache-Control', 'no-store, private');
    })->middleware('throttle:6,1')->name('infrastructure.execute');
});
