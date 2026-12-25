from pathlib import Path
import json
import unittest
from unittest.mock import patch
from deploy.render import NAMES, UNITS, render
from lx_home import Home
import wake


class Deployment(unittest.TestCase):
    def test_units(self):
        data = dict(HOST="192.168.1.20", OWNER="sample", UID="1000", HOME="/home/sample",
                    PYTHON="/opt/python", SITE="/opt/site", AGENT="/opt/hermes",
                    LIVE_PY="/opt/env/bin/python", HA_URL="https://ha.example.org:8443")
        self.assertEqual(len(NAMES), 12)
        for name in NAMES:
            unit = render((UNITS/f"lx06-{name}.service.in").read_text(), data)
            self.assertNotIn("@@", unit)
            self.assertIn("NoNewPrivileges=yes", unit)
            if name in ("announce", "bridge", "wake", "voice-trial"):
                self.assertIn("Environment=LX06_HOST=192.168.1.20", unit)
            if name == "hermes":
                self.assertIn("Environment=LX06_PERSONAL=0", unit)

    def test_invalid_options(self):
        for k, v in (("OWNER","root"), ("HOST","0.0.0.0"), ("HOST","192.168.1.20\nUser=root"),
                     ("PYTHON","/home/x/../private"), ("HA_URL","http://ha.example.org"),
                     ("LIVE_PY","/path/%u"), ("SITE","/opt/x:rw")):
            with self.assertRaises(ValueError):
                render("@@"+k+"@@", {k:v})

    def test_example_and_sensor_only(self):
        settings = Path(__file__).parent/"deploy/entities.example.json"
        reg = json.loads(settings.read_text(encoding="utf-8"))
        Home(reg)
        reg.pop("客厅吸顶灯")
        home = Home(reg)
        with patch.object(home,"change",side_effect=AssertionError("unexpected control")):
            self.assertIsNotNone(home.answer("打开客厅灯"))

    @patch("wake.subprocess.run")
    @patch("wake.provision")
    def test_enroll_is_explicit(self, provision, run):
        with patch.object(wake, "BASE", Path(__file__).parent/"kws"), \
             patch("sys.argv", ["wake.py", "enroll"]):
            wake.main()
        provision.assert_called_once_with(enroll=True)
        self.assertTrue(run.call_args.args[0][-1].startswith("set -- enroll\n"))
        with patch("sys.argv", ["wake.py","bad; command"]), self.assertRaises(SystemExit):
            wake.main()
        self.assertEqual(run.call_count,1)
