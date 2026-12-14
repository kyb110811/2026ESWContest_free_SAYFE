import unittest

from src.sensors.esp32_ble_receiver import GasThresholdLatch, parse_mq


class Esp32BleReceiverTests(unittest.TestCase):
    def test_parse_mq_from_esp32_payload(self):
        self.assertEqual(parse_mq(b"STATUS=OK,MQ=1234,MOTOR=0"), 1234)
        self.assertEqual(parse_mq("MQ = 900,STATUS=OK"), 900)
        self.assertIsNone(parse_mq(b"STATUS=OK"))

    def test_gas_threshold_crossing_and_rearm(self):
        calls = []
        latch = GasThresholdLatch(threshold=1000, on_danger=calls.append)

        results = [
            latch.update(value) for value in (900, 1100, 1300, 900, 1200)
        ]

        self.assertEqual(results, [False, True, False, False, True])
        self.assertEqual(calls, [1100, 1200])

    def test_threshold_value_itself_rearms(self):
        calls = []
        latch = GasThresholdLatch(threshold=1000, on_danger=calls.append)

        for value in (1001, 1000, 1001):
            latch.update(value)

        self.assertEqual(calls, [1001, 1001])


if __name__ == "__main__":
    unittest.main()
