<?php

use App\Models\User;
use App\Support\LabControlClient;
use App\Support\LabPresence;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\Route;
use Inertia\Inertia;

$authorize = static function (Request $request): void {
    $email = config('lab.monitor_email');
    abort_unless(is_string($email) && $email !== '' && strcasecmp((string) $request->user()?->email, $email) === 0, 403);
};

$control = static function (array $message): array {
    return LabControlClient::request($message);
};

Route::middleware('auth')->group(function () use ($authorize, $control): void {
    Route::get('/infrastructure', function (Request $request) use ($authorize) {
        $authorize($request);

        return Inertia::render('Infrastructure/Index');
    })->name('lab.infrastructure');

    Route::get('/infrastructure/status', function (Request $request) use ($authorize) {
        $authorize($request);
        $path = storage_path('app/private/lab-dashboard-v23/status.json');
        abort_unless(is_readable($path), 503, 'Windows monitoring snapshot unavailable.');
        try {
            $raw = file_get_contents($path);
            $data = json_decode((string) $raw, true, flags: JSON_THROW_ON_ERROR);
        } catch (Throwable) {
            abort(503, 'Monitoring snapshot could not be read.');
        }
        abort_unless(is_array($data), 503, 'Invalid monitoring snapshot.');
        $data['presence'] = LabPresence::snapshot($data['containers'] ?? []);

        return response()->json($data)->header('Cache-Control', 'no-store, private');
    })->name('infrastructure.status');

    Route::get('/infrastructure/operations', function (Request $request) use ($authorize, $control) {
        $authorize($request);

        return response()->json($control(['action' => 'status']))->header('Cache-Control', 'no-store, private');
    })->name('infrastructure.operations');

    Route::post('/infrastructure/operations', function (Request $request) use ($authorize, $control) {
        $authorize($request);
        $data = $request->validate([
            'action' => ['required', 'string', 'in:backup,restore-test,app-start,app-stop,app-restart,rolling-restart,lb-start,lb-stop,db-verify,db-restart,db-start,db-stop'],
            'target' => ['nullable', 'string', 'max:8'],
            'confirmation' => ['required', 'string', 'in:CONFIRM'],
            'password' => ['required', 'string', 'max:256'],
        ]);
        $user = $request->user();
        abort_unless($user instanceof User, 403);
        abort_unless(Hash::check($data['password'], (string) $user->getAuthPassword()), 403, 'Password confirmation failed.');
        $result = $control(['action' => $data['action'], 'target' => $data['target'] ?? '', 'actor' => (string) $user->getAuthIdentifier()]);

        return response()->json($result, ($result['accepted'] ?? false) ? 202 : 409)->header('Cache-Control', 'no-store, private');
    })->middleware('throttle:6,1')->name('infrastructure.execute');
});
