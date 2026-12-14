"""Run existing model-free suites with stdlib only (no pytest installation).

The Verified suite uses only pytest.mark.parametrize. Evaluate those existing
parameter expressions and run their original assertions via FunctionTestCase.
Hardware/inference benchmark scripts are deliberately not auto-discovered.
"""
import ast
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load_test(filename):
    spec = importlib.util.spec_from_file_location(Path(filename).stem, ROOT / 'tests' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parameterized_verified_suite():
    path = ROOT / 'tests/test_verified_site_translations.py'
    tree = ast.parse(path.read_text())
    cases = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith('test_'):
            decorators = list(node.decorator_list)
            if decorators:
                assert len(decorators) == 1
                assert ast.unparse(decorators[0].func) == 'pytest.mark.parametrize'
            cases.append((node.name, decorators))
            node.decorator_list = []
    tree.body = [n for n in tree.body if not (isinstance(n, ast.Import) and any(a.name == 'pytest' for a in n.names))]
    namespace = {'__file__': str(path)}
    exec(compile(tree, str(path), 'exec'), namespace)
    suite = unittest.TestSuite()
    for name, decorators in cases:
        if decorators:
            names = ast.literal_eval(decorators[0].args[0]).split(',')
            values = eval(compile(ast.Expression(decorators[0].args[1]), str(path), 'eval'), namespace)
        else:
            names, values = [], [()]
        for index, value in enumerate(values):
            args = (value,) if len(names) == 1 else tuple(value)
            suite.addTest(unittest.FunctionTestCase(
                lambda fn=namespace[name], args=args: fn(*args),
                description=f'verified.{name}[{index}]',
            ))
    return suite


def main(extra_test_files=()):
    suite = unittest.TestSuite()
    for filename in ('test_field_semantics_regression.py', 'test_construction_stt_recovery.py',
                     'test_translation_semantic_guard.py', 'test_auracast_pcm_queue.py',
                     'test_esp32_ble_receiver.py', 'test_translation_candidates.py') + tuple(extra_test_files):
        tests = unittest.defaultTestLoader.loadTestsFromModule(load_test(filename))
        print(f'{filename}: {tests.countTestCases()} cases', flush=True)
        suite.addTests(tests)
    verified = parameterized_verified_suite()
    print(f'test_verified_site_translations.py: {verified.countTestCases()} cases', flush=True)
    suite.addTests(verified)
    bluetooth = load_test('test_bluetooth_event_listener.py')
    for name in sorted(vars(bluetooth)):
        if name.startswith('test_'):
            suite.addTest(unittest.FunctionTestCase(getattr(bluetooth, name), description=name))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
