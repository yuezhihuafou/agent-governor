"""Execute the same named assertions on each snapshot. No test framework dependency."""
import contextlib
import inspect
import io
import json
import random
import runpy
import sys
import traceback

suite = runpy.run_path(sys.argv[1])
results = []
for name, test in sorted(suite.items()):
    if not name.startswith("test_"):
        continue
    random.seed(5202)
    row = dict(id=name, check=inspect.getdoc(test), passed=False)
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            test()
        row['passed'] = True
    except (Exception, SystemExit) as e:
        stack = traceback.extract_tb(e.__traceback__)
        line = next(s for s in reversed(stack) if s.filename == sys.argv[1])
        row.update(error=f'{type(e).__name__}: {str(e)[:450]}', line=line.lineno,
                   assertion=line.line, output=output.getvalue()[-400:])
    results.append(row)
assert len(results) >= 8 and all(r["check"] for r in results)
print(json.dumps(results, ensure_ascii=False, allow_nan=False))
