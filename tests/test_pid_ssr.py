import unittest

from forno_app.core.pid import PIDController, PIDGains
from forno_app.core.ssr import TimeProportioner


class PIDTests(unittest.TestCase):
    def test_output_limited_and_sign(self):
        pid = PIDController(PIDGains(kp=2.0, ki=0.1, kd=10.0))
        pid.reset(25.0)
        out = pid.update(200.0, 25.0, 1.0)
        self.assertGreaterEqual(out, 0.0)
        self.assertLessEqual(out, 100.0)
        out = pid.update(0.0, 200.0, 1.0)
        self.assertEqual(out, 0.0)

    def test_anti_windup_bounded_integral(self):
        pid = PIDController(PIDGains(kp=5.0, ki=1.0, kd=0.0))
        pid.reset(0.0)
        for _ in range(1000):
            out = pid.update(500.0, 0.0, 1.0)
            self.assertAlmostEqual(out, 100.0)
            self.assertLessEqual(pid.integral, 100.0 + 1e-9)
        self.assertLessEqual(pid.integral, 100.0)
        # Com erro invertido, a saída cai imediatamente (sem windup preso).
        out = pid.update(0.0, 50.0, 1.0)
        self.assertLess(out, 50.0)

    def test_derivative_on_measurement_no_kick_on_setpoint_step(self):
        pid = PIDController(PIDGains(kp=0.0, ki=0.0, kd=100.0), deriv_filter_tau_s=0.0)
        pid.reset(100.0)
        # Medição constante, setpoint salta 100 °C: derivada da medição = 0.
        out1 = pid.update(200.0, 100.0, 1.0)
        out2 = pid.update(200.0, 100.0, 1.0)
        self.assertAlmostEqual(out1, 0.0)
        self.assertAlmostEqual(out2, 0.0)
        # Medição subindo: derivada negativa reduz a saída (d_term < 0).
        out3 = pid.update(200.0, 102.0, 1.0)
        self.assertLess(out3, 0.0 + 1e-9)
        self.assertAlmostEqual(out3, 0.0, places=6)  # saturado em 0

    def test_derivative_term_negative_when_measurement_rises(self):
        pid = PIDController(PIDGains(kp=1.0, ki=0.0, kd=10.0), deriv_filter_tau_s=0.0)
        pid.reset(100.0)
        pid.update(100.0, 100.0, 1.0)  # erro 0, d=0
        out = pid.update(100.0, 101.0, 1.0)  # erro -1, d = -10*1 = -10
        self.assertAlmostEqual(out, 0.0)

    def test_configure_rejects_negative_gains(self):
        pid = PIDController()
        with self.assertRaises(ValueError):
            pid.configure(PIDGains(kp=-1.0, ki=0.1, kd=0.0))


class TimeProportionerTests(unittest.TestCase):
    def test_window_validation(self):
        with self.assertRaises(ValueError):
            TimeProportioner(0.5)
        with self.assertRaises(ValueError):
            TimeProportioner(6.0)
        ssr = TimeProportioner(1.0)
        with self.assertRaises(ValueError):
            ssr.set_window(7.0)

    def test_extremes(self):
        ssr = TimeProportioner(2.0)
        self.assertFalse(ssr.command(0.0, 0.0, True))
        self.assertFalse(ssr.command(100.0, 0.0, False))
        self.assertTrue(ssr.command(100.0, 0.0, True))
        self.assertFalse(ssr.command(50.0, 0.0, False))

    def test_average_duty_25_50_75(self):
        for duty in (25.0, 50.0, 75.0):
            ssr = TimeProportioner(2.0)
            on_count = 0
            total = 0
            # dt = 0.25 s, 40 janelas de 2 s = 80 s
            for i in range(1, 321):
                t = i * 0.25
                if ssr.command(duty, t, True):
                    on_count += 1
                total += 1
            measured = 100.0 * on_count / total
            self.assertAlmostEqual(measured, duty, delta=2.0, msg=f"duty {duty}")

    def test_carry_converges_with_coarse_dt(self):
        ssr = TimeProportioner(2.0)
        on_count = 0
        total = 0
        # dt = 1 s (4x mais grosseiro que a janela de 2 s) e duty 79 %
        for i in range(1, 721):
            if ssr.command(79.0, float(i), True):
                on_count += 1
            total += 1
        measured = 100.0 * on_count / total
        self.assertAlmostEqual(measured, 79.0, delta=4.0)


if __name__ == "__main__":
    unittest.main()
