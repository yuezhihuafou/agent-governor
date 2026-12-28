"""Run the complete unittest discovery in a clean interpreter, exporting actual IDs."""
import json
import sys
import unittest


class Record(unittest.TextTestResult):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.passed = []

    def addSuccess(self, test):
        self.passed.append(test.id())
        super().addSuccess(test)


result = unittest.TextTestRunner(resultclass=Record, verbosity=1).run(
    unittest.defaultTestLoader.discover('tests'))
if not result.wasSuccessful() or len(result.passed) != result.testsRun or not result.testsRun:
    sys.exit(1)
print(json.dumps(sorted(result.passed)))
