from pathlib import Path
import re
p=Path('routes/web.php')
s=p.read_text(encoding='utf-8-sig')
marker='// Control Centre authorised landing page'
if marker in s:
 print('Dashboard redirect already installed')
else:
 body="""// Control Centre authorised landing page
    $email = config('lab.monitor_email');
    if (is_string($email) && $email !== '' && strcasecmp((string) request()->user()?->email, $email) === 0) {
        return redirect()->route('lab.infrastructure');
    }
    return \Inertia\Inertia::render('Dashboard');"""
 patterns=[r"return\s+(?:\\?Inertia\\Inertia|Inertia)::render\(\s*['\"]Dashboard['\"]\s*\)\s*;",r"Route::inertia\(\s*['\"]/?dashboard['\"]\s*,\s*['\"]Dashboard['\"]\s*\)"]
 matches=[(i,m) for i,pat in enumerate(patterns) for m in re.finditer(pat,s)]
 if len(matches)!=1: raise SystemExit('Unexpected dashboard route; no route change made. Inspect routes/web.php.')
 i,m=matches[0]
 replacement=body if i==0 else "Route::get('dashboard', function () {\n    "+body+"\n})"
 p.write_text(s[:m.start()]+replacement+s[m.end():],encoding='utf-8')
 print('Dashboard redirect installed; existing route middleware preserved')
