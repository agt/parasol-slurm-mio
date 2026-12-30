"""client/slurm-mio-survey: what it finds in images, with the kubectl of test_client.py. Each image is a directory with programs."""
import os
import re
import subprocess

import test_client

TOOLS = {t: f'exec /usr/bin/{t} "$@"' for t in ("sort", "timeout")}
SURVEY = test_client.HERE + "/../client/slurm-mio-survey"


class Survey(test_client.World):
    def setUp(self):
        super().setUp()
        self.image("a:1", gcc="echo 9.4.0", **TOOLS)
        self.image("reg/b:2", R='echo "R version 4.1.2"', **TOOLS)
        with open(self.dir + "/client.conf", "a") as f:
            f.write('IMAGES="a:1 reg/b:2"\n')

    def image(self, name, **programs):
        for program, text in programs.items():
            path = f"{self.dir}/fake/images/{name.replace('/', '_').replace(':', '_')}/{program}"
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("#!/bin/bash\n" + text + "\n")
                os.fchmod(f.fileno(), 0o755)

    def survey(self, *args, **env):
        return subprocess.run([SURVEY, *args], cwd=self.home, env={**self.env, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def found(self, name="site.images"):
        """The parts of the file: image -> its lines."""
        with open(f"{self.dir}/{name}") as f:
            return {part.partition("\n")[0]: part for part in re.split("(?m)^image ", f.read())[1:]}

    def test_all_images_of_the_site(self):
        r = self.survey()
        self.assertEqual(r.returncode, 0, r.stderr)
        found = self.found()
        self.assertEqual(list(found), ["a:1", "reg/b:2"])
        self.assertRegex(found["a:1"], r"^a:1\ndigest sha256:abc\ndate 20\d\d-\d\d-\d\d\n(.+\n)*command gcc 9\.4\.0\n(.+\n)*end\n$")
        self.assertIn("\ncommand R 4.1.2\n", found["reg/b:2"])
        self.assertEqual(len([c for c in self.calls("delete") if len(c) > 3]), 1)           # both pods, and nothing stays there
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith("site")], ["site.images"])

    def test_the_pod(self):
        self.survey("--workspace", "ORG_B", "a:1")
        with open(self.dir + "/fake/survey-pod") as f:
            text = f.read()
        self.assertIn('"dsmlp/course": "ORG_B"', text)
        self.assertNotIn("slurm-mio/cluster", text)                 # or a head would take it for one of its own

    def test_one_image_again(self):
        self.survey()
        self.image("a:1", gcc="echo 13.3.0")
        self.assertEqual(self.survey("a:1").returncode, 0)
        found = self.found()
        self.assertIn("\ncommand gcc 13.3.0\n", found["a:1"])
        self.assertIn("\ncommand R 4.1.2\n", found["reg/b:2"])

    def test_an_image_that_is_no_longer_named(self):
        self.survey()
        with open(self.dir + "/client.conf", "a") as f:
            f.write("IMAGES=reg/b:2\n")
        self.survey()
        self.assertEqual(list(self.found()), ["reg/b:2"])

    def test_one_that_fails(self):
        """The others count, and what was known of this one stays."""
        self.survey()
        os.rename(self.dir + "/fake/images/a_1", self.dir + "/fake/images/gone")
        r = self.survey()
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stderr, r"error: a:1: ImagePullBackOff: there is no such image\. What was known from 20\d\d-\d\d-\d\d stays")
        self.assertIn("\ncommand gcc 9.4.0\n", self.found()["a:1"])
        self.assertIn("reg/b:2", self.found())

    def test_half_an_answer(self):
        self.order("cut", "40")
        r = self.survey("-o", self.dir + "/other")
        self.assertEqual(r.returncode, 1)
        self.assertIn("its answer is not complete", r.stderr)
        self.assertEqual(self.found("other"), {})

    def test_nothing_found(self):
        self.image("c:3", **{**TOOLS, "sort": "true"})
        self.assertIn("its answer is not complete", self.survey("c:3").stderr)

    def test_what_cannot_be_done(self):
        for args, env, says in ((["--ouput", "x"], {}, "there is no option --ouput"), (['a"b'], {}, "this is no name of an image"), (["-o", "/none/x"], {}, "cannot write to /none"),
                                ([], {"K8S_COURSE": ""}, "no default workspace")):
            r = self.survey(*args, **env)
            self.assertEqual(r.returncode, 1)
            self.assertIn(says, r.stderr)
        self.assertFalse(os.path.exists(self.dir + "/fake/log"))

    def test_the_help(self):
        r = self.survey("--help")
        self.assertIn("slurm-mio-survey IMAGE...", r.stdout)
        self.assertNotIn("#!", r.stdout)


# Its own tests run in test_client.py
del test_client.World
