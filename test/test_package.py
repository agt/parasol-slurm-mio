"""recipe/build-client.sh and the manual page: what is in the packages of the client, and that the client runs from there."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import test_client

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = HERE + "/.."
IMAGE = "ghcr.io/other/slurm-head:26.11.2-rc4"


def read(path):
    with open(path) as f:
        return f.read()


def build(*args):
    return subprocess.run([TOP + "/recipe/build-client.sh", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)


class Page(unittest.TestCase):
    def test_every_option_and_setting_is_in_it(self):
        script, page = read(TOP + "/client/slurm-mio"), read(TOP + "/client/slurm-mio.1").replace("\\-", "-")
        options = {o for line in re.findall(r"(?m)^        (-[a-z|-]+)\)", script) for o in line.split("|")}
        settings = set(re.findall(r"(?m)^#   ([A-Z_]{4,}) ", script))
        self.assertLessEqual({"-w", "--image", "--stop"}, options)
        self.assertLessEqual({"IMAGE", "SETTINGS", "ONLY_WORKSPACE"}, settings)
        for word in options | settings:
            self.assertRegex(page, r"(?m)^\.(TP\n\.)?BR? (.* )?" + word + r"\b")


@unittest.skipUnless(shutil.which("dpkg-deb") and shutil.which("zip") and shutil.which("unzip"), "needs dpkg-deb, zip and unzip")
class Packages(test_client.World):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.out)
        r = build("--image", IMAGE, "--out", cls.out)
        assert r.returncode == 0, r.stderr
        cls.deb, cls.zip = r.stdout.split()
        subprocess.run(["dpkg-deb", "-x", cls.deb, cls.out + "/deb"], check=True, capture_output=True)
        subprocess.run(["unzip", "-q", cls.zip, "-d", cls.out + "/zip"], check=True)
        cls.trees = [cls.out + "/deb/opt/slurm-mio", cls.out + "/zip/slurm-mio-client-26.11.2-rc4"]

    def test_the_files(self):
        self.assertEqual(sorted(os.listdir(self.out)), ["deb", "slurm-mio-client-26.11.2-rc4.deb", "slurm-mio-client-26.11.2-rc4.zip", "zip"])
        for tree in self.trees:
            files = {os.path.relpath(os.path.join(d, f), tree): oct(os.stat(os.path.join(d, f)).st_mode & 0o777) for d, _, names in os.walk(tree) for f in names}
            self.assertEqual(files, {"LICENSE": "0o644", "client/slurm-mio": "0o755", "client/slurm-mio-survey": "0o755", "client/probe.sh": "0o755", "client/client.conf": "0o644", "client/head.json": "0o644", "share/man/man1/slurm-mio.1.gz": "0o644"})

    def test_what_dpkg_puts_outside_opt(self):
        """Only the link to the page, and the licence. And it asks no question about client.conf, which has to be that of the new build."""
        listing = subprocess.run(["dpkg-deb", "-c", self.deb], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual({line.split()[1] for line in listing}, {"root/root"})
        outside = [line for line in listing if not line.startswith("d") and " ./opt/slurm-mio/" not in line]
        self.assertEqual(sorted(line.split(" ./")[1] for line in outside), ["usr/share/doc/slurm-mio-client/copyright", "usr/share/man/man1/slurm-mio.1.gz -> /opt/slurm-mio/share/man/man1/slurm-mio.1.gz"])
        control = subprocess.run(["dpkg-deb", "-I", self.deb], capture_output=True, text=True, check=True).stdout
        self.assertNotIn("conffiles", control)
        self.assertIn(read(TOP + "/LICENSE"), read(self.out + "/deb/usr/share/doc/slurm-mio-client/copyright"))

    def test_the_client_starts_the_image_of_the_build(self):
        """And what the site has changed counts, too."""
        there = f"user=u NAMESPACE=u CLUSTER=c SLURM={self.dir}/slurm WORKSPACES='^({self.dir}/fs/([^/]+)/home/u)(/.*)?$' PROC={self.dir}/proc\n"
        env = {k: v for k, v in self.env.items() if k != "SLURM_MIO_CLIENT_CONF"}
        for number, tree in enumerate(self.trees):
            self.assertIn(f"HEAD_IMAGE={IMAGE}\n", read(tree + "/client/client.conf"))
            with open(tree + "/client/site.conf", "w") as f:
                f.write(there + f"IMAGE=site-{number}\n")
            self.addCleanup(os.remove, tree + "/client/site.conf")
            r = subprocess.run([tree + "/client/slurm-mio", "echo", "hello"], cwd=self.home, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout), (0, "hello\n"), r.stderr)
            self.assertEqual({c["name"]: c["image"] for c in self.pod()["spec"]["containers"]}, {"shell": f"site-{number}", "slurmctld": IMAGE})
            subprocess.run([tree + "/client/slurm-mio", "--stop"], cwd=self.home, env=env, stdin=subprocess.DEVNULL, check=True, timeout=60)

    def test_a_release_is_newer_than_its_candidates(self):
        def version(tag):
            deb = build("--image", "x/slurm-head:" + tag, "--out", self.dir + "/out").stdout.split()[0]
            return subprocess.run(["dpkg-deb", "-f", deb, "Version"], capture_output=True, text=True, check=True).stdout.strip()
        versions = [version(t) for t in ("26.11.1-rc3", "26.11.1-rc10", "26.11.1", "26.11.1-2", "26.11.2-rc1")]
        for old, new in zip(versions, versions[1:]):
            self.assertEqual(subprocess.run(["dpkg", "--compare-versions", old, "lt", new]).returncode, 0, (old, new))

    def test_what_is_no_image_or_version(self):
        for args, said in (([], "which image"), (["--image", "ghcr.io/agt/slurm-head"], "is not an image with a tag"), (["--image", "x:5000/slurm-head"], "is not an image with a tag"),
                           (["--image", "x/slurm-head:latest"], "begin with a digit"), (["--imgae", "x"], "is not known")):
            r = build(*args, "--out", self.dir + "/out")
            self.assertEqual(r.returncode, 1)
            self.assertIn(said, r.stderr)
        self.assertFalse(os.path.exists(self.dir + "/out"))


# Its own tests run in test_client.py
del test_client
