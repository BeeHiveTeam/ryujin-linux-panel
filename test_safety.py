"""Safety regression tests. Never require or open physical USB devices."""
import gzip
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import hardware
import panel
from history_store import HistoryStore
from validation import parse_request


class SafetyTests(unittest.TestCase):
    def test_write_block_before_open(self):
        with patch.object(hardware.os, 'open') as opened:
            with self.assertRaises(hardware.HardwareWritesDisabled):
                hardware.open_hid(hardware.LCD_ID)
            opened.assert_not_called()

    def test_write_block_even_with_existing_fd(self):
        with patch.object(hardware.os, 'write') as write:
            for opcode in (0x1a, 0x21, 0x51, 0x5c, 0x35, 0x40):
                with self.assertRaises(hardware.HardwareWritesDisabled):
                    hardware.send_report(123, bytes((0xec, opcode)))
            write.assert_not_called()

    def test_invalid_modes_never_open_usb(self):
        with patch.object(panel, 'open_hid') as opened:
            for mode in (True, False, -1, 3, [], {}, None, 'reboot', 'on'):
                with self.assertRaises(ValueError):
                    panel.set_lcd(mode)
            opened.assert_not_called()

    def test_strict_request_schema(self):
        for data in ({'animation': True}, {'mode': []}, {'mode': {}},
                     {'mode': 'clock', 'animation': 0}, {'mode': 'text'},
                     {'mode': 'text', 'text': '\x00'}, {'mode': 'text', 'text': 'x'*97},
                     {'mode': 'off', 'extra': 1}, {'mode': 1}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_request('/api/lcd', data)
        self.assertEqual(parse_request('/api/aura', {'mode': 'off'}), 'off')
        with self.assertRaises(ValueError):
            parse_request('/api/aura', {'color': 'off'})

    def test_failure_stops_mode_and_preserves_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / 'lcd-profile.json'
            profile.write_text('{"mode":"off"}')
            with patch.object(panel, 'PROFILE', profile), patch.object(panel, 'open_hid', side_effect=OSError('denied')):
                panel.LCD_STATE['mode'] = 'clock'
                with self.assertRaises(OSError):
                    panel.set_lcd('text', 'new text')
                self.assertIsNone(panel.LCD_STATE['mode'])
                self.assertEqual(profile.read_text(), '{"mode":"off"}')

    def test_no_profile_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / 'lcd-profile.json'
            profile.write_text('{broken')
            with patch.object(panel, 'PROFILE', profile), patch.object(panel, 'open_hid') as opened, patch.object(panel.time, 'sleep', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    panel.update_lcd()
                opened.assert_not_called()

    def test_partial_transaction_clears_active_mode(self):
        with patch.object(panel, 'open_hid', return_value=42), patch.object(panel.os, 'close'), patch.object(panel, 'hid_command', side_effect=[b'ack', OSError('timeout')]):
            with self.assertRaises(OSError):
                panel.set_lcd('clock')
            self.assertIsNone(panel.LCD_STATE['mode'])


class SamplerTests(unittest.TestCase):
    def test_sampler_survives_sensor_and_workload_failures(self):
        archived = []
        with patch.object(panel, "HISTORY", panel.deque(maxlen=360)), patch.object(panel, "CURRENT_PWM_PERCENT", None), \
                patch.object(panel, "sensors", side_effect=[OSError(), {"time": 6, "cpu": 45}]), \
                patch.object(panel.time, "sleep", side_effect=(None, InterruptedError)), \
                patch.object(panel, "WorkloadSampler") as sampler, self.assertLogs(level="ERROR"), \
                patch.object(panel.ARCHIVE, "save", side_effect=lambda rows, now: archived.extend(rows)):
            sampler.return_value.read.side_effect = [OSError(), {"start": float("nan")}]
            with self.assertRaises(InterruptedError):
                panel.sample()
            self.assertEqual(len(archived), 2)
            self.assertEqual(archived[-1]["cpu"], 45)
            self.assertNotIn("workload_json", archived[-1])

    def test_live_pwm_and_archive_share_the_sample_and_keep_disconnect_null(self):
        duty = {"pump": 100, "internal": 0, "radiator": 63}
        readings = [{"time": 1, "pump": 2700, "pwm_percent": duty}, {"time": 6, "cpu": 45}]
        observed = []
        archived = []

        def finish_sample(_):
            observed.append(panel.CURRENT_PWM_PERCENT)
            if len(observed) == 2:
                raise InterruptedError

        with patch.object(panel, "HISTORY", panel.deque(maxlen=360)), patch.object(panel, "CURRENT_PWM_PERCENT", None), \
                patch.object(panel, "sensors", side_effect=readings), patch.object(panel.time, "sleep", finish_sample), \
                patch.object(panel, "WorkloadSampler") as sampler, \
                patch.object(panel.ARCHIVE, "save", side_effect=lambda rows, now: archived.extend(rows)):
            sampler.return_value.read.side_effect = (None, {"start": 1})
            with self.assertRaises(InterruptedError):
                panel.sample()
            self.assertEqual(observed, [duty, None])
            self.assertEqual(list(panel.HISTORY), [
                {"time": 1, "pump": 2700, "pump_pwm_pct": 100, "internal_pwm_pct": 0, "radiator_pwm_pct": 63},
                {"time": 6, "cpu": 45, "pump_pwm_pct": None, "internal_pwm_pct": None, "radiator_pwm_pct": None},
            ])
            self.assertEqual(archived[0], panel.HISTORY[0])
            self.assertEqual(archived[1], {**panel.HISTORY[1], "workload_json": '{"start":1}'})
            self.assertEqual([call.args[0] for call in sampler.return_value.read.call_args_list], [1, 6])

    def test_disk_failure_keeps_live_samples_and_retries_the_backlog(self):
        readings = [{"time": panel.time.time() - i, "cpu": 45 + i} for i in (3, 2, 1)]
        batches = []

        def save(pending, now):
            batches.append(list(pending))
            if len(batches) == 1:
                raise OSError("disk full")

        with patch.object(panel, "HISTORY", panel.deque(maxlen=360)), patch.object(panel, "ARCHIVE_ERROR", False), \
                patch.object(panel.ARCHIVE, "save", side_effect=save), \
                patch.object(panel, "WorkloadSampler") as sampler, \
                patch.object(panel, "sensors", side_effect=readings), \
                patch.object(panel.time, "monotonic", side_effect=(100, 100, 105, 135)), \
                patch.object(panel.time, "sleep", side_effect=(None, None, InterruptedError)), \
                self.assertLogs(level="WARNING"):
            sampler.return_value.read.return_value = None
            with self.assertRaises(InterruptedError):
                panel.sample()
            self.assertEqual(list(panel.HISTORY), readings)
            self.assertEqual(batches, [readings[:1], readings])
            self.assertFalse(panel.ARCHIVE_ERROR)


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = panel.BoundedHTTPServer(('127.0.0.1', 0), panel.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, body, origin='http://127.0.0.1:18765', host='127.0.0.1:18765', path='/api/lcd'):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        connection.request('POST', path, json.dumps(body),
                           {'Host': host, 'Origin': origin, 'Content-Type': 'application/json'})
        response = connection.getresponse()
        status = response.status
        response.read()
        connection.close()
        return status

    def test_valid_action_is_blocked(self):
        with patch.object(hardware.os, 'open') as opened:
            self.assertEqual(self.request({'mode': 'clock'}), 503)
            opened.assert_not_called()

    def test_cooling_default_lock_and_ambiguous_request(self):
        with patch.object(panel.cooling, "controller") as find:
            self.assertEqual(self.request({"channel":"pump","target":99}, path="/api/cooling"), 403)
            find.assert_not_called()
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        with patch.object(panel.lcd_power, "call_service") as service:
            try:
                conn.request("POST", "/api/lcd", '{"mode":"on","mode":"off"}',
                             {"Host":"localhost:18765","Origin":"http://localhost:18765","Content-Type":"application/json"})
                self.assertEqual(conn.getresponse().status, 400)
                service.assert_not_called()
            finally:
                conn.close()

    def test_only_explicit_same_origin_lcd_power_requests_reach_service(self):
        with patch.object(panel.lcd_power, 'call_service', return_value=(200, {'profile': 'observed_off'})) as service:
            self.assertEqual(self.request({'mode': 'off'}, 'https://example.com'), 403)
            self.assertEqual(self.request({'mode': 'off', 'text': 'x'}), 400)
            self.assertEqual(self.request({'mode': 'on'}, 'https://example.com'), 403)
            self.assertEqual(self.request({'mode': 'on', 'animation': 0}), 400)
            self.assertEqual(self.request({'mode': 'on', 'text': 'x'}), 400)
            self.assertEqual(self.request({'mode': 'restore'}), 400)
            service.assert_not_called()
            self.assertEqual(self.request({'mode': 'off'}), 200)
            service.assert_called_once_with('off')
            service.reset_mock()
            self.assertEqual(self.request({'mode': 'on'}), 200)
            service.assert_called_once_with('on')

    def test_lcd_power_read_checks_host_and_propagates_service_status(self):
        with patch.object(panel.lcd_power, 'call_service', return_value=(503, {'profile': 'unknown'})) as service:
            for host, code in [('foreign:28765', 403), ('127.0.0.1:28765', 503)]:
                conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
                try:
                    conn.request('GET', '/api/lcd/power', headers={'Host': host})
                    response = conn.getresponse()
                    self.assertEqual(response.status, code)
                    if code == 503:
                        self.assertEqual(json.loads(response.read())['profile'], 'unknown')
                finally:
                    conn.close()
            service.assert_called_once_with('read')

    def test_foreign_origin_rejected(self):
        self.assertEqual(self.request({'mode': 'off'}, 'https://example.com'), 403)

    def test_bad_payload_rejected(self):
        self.assertEqual(self.request({'mode': []}), 400)

    def test_dashboard_and_stylesheet_load_on_both_tunnel_ports(self):
        for port in (18765, 28765):
            with self.subTest(port=port):
                for path, mime in [('/', 'text/html'), ('/?lang=en', 'text/html'), ('/?lang=ru', 'text/html'),
                                   ('/panel.css', 'text/css'), ('/i18n.js', 'text/javascript')]:
                    conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
                    try:
                        conn.request('GET', path, headers={'Host': f'127.0.0.1:{port}'})
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.headers.get_content_type(), mime)
                        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                        body = response.read()
                        if mime == 'text/html':
                            self.assertIn(b'<style>', body)
                            self.assertNotIn(b'href="/panel.css"', body)
                            self.assertIn((Path(panel.__file__).parent / "panel.css").read_bytes(), body)
                            self.assertNotIn(b'src="/i18n.js"', body)
                            self.assertIn((Path(panel.__file__).parent / "i18n.js").read_bytes(), body)
                        elif mime == 'text/css':
                            self.assertIn(b'.app-shell', body)
                        else:
                            self.assertIn(b'const panelLanguage', body)
                    finally:
                        conn.close()

    def test_live_status_resumes_at_cursor_or_supplies_replacement_history(self):
        readings = [{"time": 100.25, "cpu": 45}, {"time": 105.5, "cpu": 46}]
        with patch.object(panel, "HISTORY", readings), patch.object(panel, "device_status", return_value={"detected": True}):
            for url, code, after, rows in (
                ("", 200, None, readings), ("?after=100.25", 200, 100.25, readings[1:]),
                ("?after=105.5", 200, 105.5, []), ("?after=1", 200, None, readings),
                ("?after=1000", 200, None, readings), ("?after=nan", 400, None, None),
                ("?after=1&after=2", 400, None, None), ("?other=100", 400, None, None),
            ):
                with self.subTest(url=url):
                    conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
                    try:
                        conn.request("GET", "/api/status" + url, headers={"Host": "127.0.0.1:28765"})
                        response = conn.getresponse()
                        data = json.loads(response.read())
                        self.assertEqual(response.status, code)
                        if code == 200:
                            self.assertEqual(data["after"], after)
                            self.assertEqual(data["oldest"], 100.25)
                            self.assertEqual(data["samples"], rows)
                            self.assertTrue(data["lcd"]["detected"])
                    finally:
                        conn.close()

    def test_panel_compresses_large_reads_only_when_accepted(self):
        plain = (Path(panel.__file__).parent / "panel.css").read_bytes()
        for encoding, gzip_expected in [("gzip, br", True), ("*", True), ("*;q=1, gzip;q=0", False), ("identity", False)]:
            with self.subTest(encoding=encoding):
                conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
                try:
                    conn.request("GET", "/panel.css", headers={"Host": "127.0.0.1:28765", "Accept-Encoding": encoding})
                    response = conn.getresponse()
                    body = response.read()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Vary"), "Accept-Encoding")
                    self.assertEqual(int(response.getheader("Content-Length")), len(body))
                    self.assertEqual(response.getheader("Content-Encoding"), "gzip" if gzip_expected else None)
                    self.assertEqual(gzip.decompress(body) if gzip_expected else body, plain)
                finally:
                    conn.close()

    def test_browser_can_use_a_preopened_channel_after_five_seconds(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.connect()
            time.sleep(6)
            conn.request("GET", "/", headers={"Host": "127.0.0.1:28765"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"<style>", response.read())
        finally:
            conn.close()

    def test_daily_archive_and_csv_use_saved_samples_only(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / "history.sqlite3")
            try:
                stamp = panel.time.time() - 3
                store.save([{"time": stamp, "cpu": 71.125, "pump": 2720}], stamp)
                with patch.object(panel, "ARCHIVE", store), patch.object(panel, "sensors") as sense, \
                        patch.object(panel, "open_hid") as usb, patch.object(panel, "change_zone") as rgb:
                    for endpoint in ("/api/history/24h", "/api/history/24h.csv"):
                        for host, expected in (("127.0.0.1:28765", 200), ("foreign:28765", 403)):
                            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
                            try:
                                conn.request("GET", endpoint, headers={"Host": host})
                                response = conn.getresponse()
                                self.assertEqual(response.status, expected)
                                body = response.read()
                                if expected == 200 and endpoint.endswith(".csv"):
                                    self.assertIn(b"71.125,2720", body)
                                if expected == 200 and not endpoint.endswith(".csv"):
                                    self.assertEqual(json.loads(body)["peaks"], [{"time": stamp, "cpu": 71.125}])
                            finally:
                                conn.close()
                    sense.assert_not_called()
                    usb.assert_not_called()
                    rgb.assert_not_called()
            finally:
                store.close()

    def test_peak_view_uses_only_the_archive_and_validates_the_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            store = HistoryStore(Path(directory) / "samples.sqlite3")
            try:
                stamp = panel.time.time() - 3
                store.save([{"time": stamp, "cpu": 77, "fan1": 1200, "radiator_pwm_pct": 0}], stamp)
                base = "/api/history/peak"
                cases = [(f"?time={stamp}", 200), (f"?time={stamp + 0.1}", 404), ("?time=nan", 400),
                         ("?time=inf", 400), ("?time=1&time=2", 400), ("", 400), ("?other=1", 400)]
                with patch.object(panel, "ARCHIVE", store), patch.object(panel, "sensors") as sensors, \
                        patch.object(panel, "open_hid") as usb, patch.object(panel, "change_zone") as rgb:
                    for query, code in cases:
                        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
                        try:
                            conn.request("GET", base + query, headers={"Host": "127.0.0.1:28765"})
                            response = conn.getresponse()
                            self.assertEqual(response.status, code, query)
                            result = json.loads(response.read())
                            if code == 200:
                                self.assertEqual(result["time"], stamp)
                                self.assertEqual((result["samples"][0]["fan1"],
                                                  result["samples"][0]["radiator_pwm_pct"]), (1200, 0))
                        finally:
                            conn.close()
                    self.assertEqual(self.request({}, path=base), 404)
                    sensors.assert_not_called()
                    usb.assert_not_called()
                    rgb.assert_not_called()
            finally:
                store.close()

    def test_alternate_ssh_tunnel_preserves_same_origin_rgb_controls(self):
        body = {'target': 'a' * 64, 'color': '#123456'}
        for name in ('127.0.0.1', 'localhost'):
            host = f'{name}:28765'
            with self.subTest(name=name), patch.object(panel, 'change_zone', return_value={}) as change:
                self.assertEqual(self.request(body, 'http://' + host, host, '/api/openrgb/zone'), 200)
                change.assert_called_once_with(body['target'], body['color'])

    def test_alternate_tunnel_rejects_mismatched_origins_and_hosts(self):
        with patch.object(panel, 'change_zone') as change:
            for host, origin in [('127.0.0.1:28765', 'http://127.0.0.1:18765'),
                                 ('untrusted.example:28765', 'http://untrusted.example:28765'),
                                 ('127.0.0.1:28766', 'http://127.0.0.1:28766')]:
                self.assertEqual(self.request({}, origin, host, '/api/openrgb/zone'), 403)
            change.assert_not_called()


if __name__ == '__main__':
    unittest.main()
