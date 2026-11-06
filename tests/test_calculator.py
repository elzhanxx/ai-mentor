import unittest

from mentor_local.calculator import calculate, execute_calculator_call


class CalculatorChecks(unittest.TestCase):
    def test_sum_is_checked_by_arithmetic_not_the_models_claim(self):
        self.assertEqual(calculate('1200+800+600'), '2600')
        self.assertEqual(calculate('900*14*(1-0.1)'), '11340')

    def test_decimal_input_does_not_get_binary_float_rounding(self):
        self.assertEqual(calculate('0.1+0.2'), '0.3')
        self.assertEqual(calculate('(12.50 - 2.5)/4'), '2.5')

    def test_negative_values_and_zero_are_preserved(self):
        self.assertEqual(calculate('-(5-2)*3'), '-9')
        self.assertEqual(calculate('-0.00'), '0')
        self.assertEqual(calculate('(1/3)*3'), '1')
        self.assertTrue(calculate('1/3').startswith('1/3 (приблизительно '))

    def test_division_by_zero_has_an_actionable_error(self):
        with self.assertRaisesRegex(ValueError, 'ноль'):
            calculate('4/(2-2)')

    def test_names_calls_and_python_objects_are_not_executed(self):
        for expression in ["__import__('os').getcwd()", 'open("x")', 'True+1', '(1).__class__', '[1,2]', '2**1000000']:
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                calculate(expression)

    def test_excessive_size_depth_and_nonfinite_values_are_rejected(self):
        for expression in ['9'*31, '1+('*20+'1'+')'*20, '1e999', '1+'*130+'1']:
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                calculate(expression)

    def test_a_model_cannot_select_a_different_function(self):
        with self.assertRaisesRegex(ValueError, 'недоступный'):
            execute_calculator_call({'function': {'name': 'run_shell', 'arguments': {'expression': '1+1'}}})
        self.assertEqual(execute_calculator_call({'function': {'name': 'calculator', 'arguments': {'expression': '1+2'}}})['result'], '3')


if __name__ == '__main__':
    unittest.main()
