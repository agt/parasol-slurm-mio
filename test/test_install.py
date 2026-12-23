"""test/live/install.sh: the files that it puts into the workspace, with the paths of this machine and those of the pods."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = "mkdir -p {0}/bin {0}/sbin {0}/lib/slurm; for f in bin/sbatch bin/squeue sbin/slurmctld sbin/slurmd; do printf '#!/bin/bash\\n# {1}\\n' > {0}/$f; chmod 755 {0}/$f; done\n"


class Install(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.root = self.dir + "/fs/ORG_A/home/u"                   # the workspace, as this machine shows it. In the pods it is /home/u
        self.repo, self.run_dir = self.root + "/src/repo", self.root + "/slurm-mio-runtime"
        self.workspaces = f"^({self.dir}/fs/([^/]+)/home/u)(/.*)?$"
        for d in ("/login", "/fake", "/proc", "/build", "/fs/ORG_B/home/u"):
            os.makedirs(self.dir + d)
        for d in ("client", "head", "job", "recipe", "test/live"):
            shutil.copytree(f"{HERE}/../{d}", f"{self.repo}/{d}")
        self.recipe("one")
        with open(self.dir + "/fake/places", "w") as f:
            json.dump({"/home/u/": self.root + "/", "/build/": self.dir + "/build/"}, f)
        self.env = {"PATH": f"{HERE}/fake:/usr/bin:/bin", "HOME": self.dir + "/login", "FAKE": self.dir + "/fake", "PARASOL_TEST_USER": "u", "WORKSPACES": self.workspaces}

    def recipe(self, what, end=""):
        """Instead of the real one, which takes many minutes."""
        with open(self.repo + "/recipe/build-slurm.sh", "w") as f:
            f.write("SLURM=26.11.1\nset -e\n[[ $1 == --work && $3 == --out ]]\necho building " + what + "\n" + end + "\n" + TREE.format("$4/slurm-$SLURM", what))

    def install(self, *args, **env):
        r = subprocess.run([self.repo + "/test/live/install.sh", *args], cwd=self.dir, env={**self.env, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stderr

    def conf(self, run=None):
        with open((run or self.run_dir) + "/client/client.conf") as f:
            return dict(line.strip().split("=", 1) for line in f if not line.startswith("#"))

    def here(self, path):
        """A path of the pods, on this machine."""
        self.assertTrue(path.startswith("/home/u/"), path)
        return self.root + path[len("/home/u"):]

    def builds(self):
        with open(self.dir + "/fake/log") as f:
            return sum(json.loads(line)[0] == "create" for line in f)

    def test_all_that_the_pods_need_is_there(self):
        with open(self.dir + "/fake/build-waits", "w") as f:
            f.write("Pending\n")
        rc, err = self.install()
        self.assertEqual(rc, 0, err)
        self.assertIn("building one", err)
        conf = self.conf()
        self.assertTrue(os.access(self.here(conf["SLURM"]) + "/sbin/slurmctld", os.X_OK))
        self.assertTrue(os.access(self.here(conf["HEAD_COMMAND"]), os.X_OK))
        self.assertTrue(os.access(self.run_dir + "/job/node-entry.sh", os.X_OK))
        self.assertEqual(conf["HEAD_IMAGE"], conf["IMAGE"])
        with open(self.dir + "/fake/build-pod") as f:
            pod = json.load(f)
        self.assertEqual(pod["metadata"]["labels"]["dsmlp/course"], "ORG_A")
        self.assertEqual([f for f in os.listdir(self.run_dir) if f.endswith((".new", ".old"))], [])

    def test_the_program_of_the_controller(self):
        """It finds the code, its data and the scripts of the jobs in the directory, and the pods of jobs get the same Slurm."""
        self.assertEqual(self.install()[0], 0)
        conf = self.conf()
        with open(self.here(conf["HEAD_COMMAND"])) as f:
            text = f.read().replace("/home/u/", self.root + "/")
        self.assertEqual(text.count("-m slurm_mio.head"), 1)
        look = ("import json; from slurm_mio import head, pods, shape, conf; h = head.Head(); s = shape.Shape(1, 1, 1024, 0, \"\"); "
                "print(json.dumps([h.cluster, head.__file__, h.right_place(), pods.job_manifest(\"g\", \"5\", s, {}, h.cluster, h.settings, [])]))")
        env = {"HOME": self.root, "USER": "u", "SLURM_PREFIX": self.here(conf["SLURM"]), "SLURM_MIO_CLUSTER": conf["CLUSTER"], "SLURM_MIO_WORKSPACE": "ORG_A",
               "SLURM_MIO_NAMESPACE": "u", "SLURM_MIO_SERVICE": "s", "SLURM_MIO_IMAGE": "img", "SLURM_MIO_HEAD_IMAGE": "img"}
        r = subprocess.run(["bash", "-c", text.replace("-m slurm_mio.head", f"-c '{look}'")], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        cluster, file, trouble, manifest = json.loads(r.stdout)
        self.assertEqual((file, trouble), (self.run_dir + "/head/slurm_mio/head.py", ""))
        self.assertEqual((cluster["data"], cluster["job_prefix"]), (self.run_dir + "/data", conf["CLUSTER"]))
        self.assertNotIn("initContainers", manifest["spec"]["template"]["spec"])    # the pods see it in the workspace
        job = manifest["spec"]["template"]["spec"]["containers"][0]
        variables = {e["name"]: e["value"] for e in job["env"]}
        self.assertEqual((variables["SLURM_MIO_PREFIX"], variables["SLURM_MIO_DATA"]), (self.here(conf["SLURM"]), self.run_dir + "/data"))
        self.assertRegex(job["command"][-1], f"^{self.run_dir}/data/job/[0-9a-f]+/node-entry.sh$")

    def client(self, *args, cwd):
        env = {k: v for k, v in self.env.items() if k != "WORKSPACES"}
        return subprocess.run([self.run_dir + "/client/slurm-mio", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def test_slurm_mio_on_the_login_node(self):
        """It is called by the path of the login node, and tells Kubernetes those of the pods."""
        self.assertEqual(self.install()[0], 0)
        conf = self.conf()
        with open(self.run_dir + "/client/client.conf", "a") as f:
            f.write(f"user=u NAMESPACE=u WORKSPACES='{self.workspaces}' PROC={self.dir}/proc\n")
        os.makedirs(self.dir + "/login/src")                        # "cd" goes to $HOME here, which stands for the pods' home
        for cwd, said in ((self.root + "/src", "/login/src"), (self.dir + "/login", "/login")):
            r = self.client("pwd", cwd=cwd)
            self.assertEqual((r.returncode, r.stdout), (0, self.dir + said + "\n"), r.stderr)
        with open(self.dir + "/fake/deployment") as f:
            deployment = json.load(f)
        self.assertNotRegex(json.dumps(deployment), "@[A-Z_]+@")
        self.assertEqual(deployment["spec"]["template"]["metadata"]["labels"]["dsmlp/course"], "ORG_A")
        head = next(c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "slurmctld")
        self.assertEqual(head["command"][-1], "/home/u/slurm-mio-runtime/bin/slurm-mio-head")
        self.assertEqual(next(e["value"] for e in head["env"] if e["name"] == "SLURM_PREFIX"), conf["SLURM"])
        for args, cwd in (([], self.dir + "/fs/ORG_B/home/u"), (["-w", "ORG_B"], self.dir)):
            r = self.client(*args, "true", cwd=cwd)
            self.assertEqual(r.returncode, 1)
            self.assertIn("works only in the workspace ORG_A, and not in ORG_B", r.stderr)

    def test_again(self):
        """New code, but the same Slurm, unless another one is asked for. The old one stays, for the head that runs."""
        self.assertEqual(self.install()[0], 0)
        first = self.conf()
        os.makedirs(self.run_dir + "/data")
        with open(self.repo + "/job/common.sh", "a") as f:
            f.write("# changed\n")
        self.recipe("two")
        self.assertEqual(self.install()[0], 0)
        self.assertEqual((self.conf(), self.builds()), (first, 1))
        with open(self.run_dir + "/job/common.sh") as f:
            self.assertIn("# changed", f.read())
        self.assertEqual(self.install("--build")[0], 0)
        self.assertEqual(self.builds(), 2)
        self.assertNotEqual(self.conf()["SLURM"], first["SLURM"])
        self.assertTrue(os.path.exists(self.here(first["SLURM"]) + "/sbin/slurmctld"))
        self.assertTrue(os.path.isdir(self.run_dir + "/data"))

    def test_a_slurm_that_is_built(self):
        subprocess.run(["bash", "-c", TREE.format(self.dir + "/tree", "x")], check=True)
        rc, err = self.install("--slurm", self.dir + "/tree")
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.access(self.here(self.conf()["SLURM"]) + "/sbin/slurmd", os.X_OK))
        self.assertFalse(os.path.exists(self.dir + "/fake/log"))    # nothing asked of Kubernetes

    def test_a_build_that_fails(self):
        self.recipe("one", "echo wrong checksum; exit 1")
        rc, err = self.install()
        self.assertEqual(rc, 1)
        self.assertIn("wrong checksum", err)
        self.assertIn("error: the build ended with: Failed", err)
        self.recipe("one")
        self.assertEqual(self.install()[0], 0)

    def test_the_directory(self):
        other = self.root + "/other/place"
        self.assertEqual(self.install(other)[0], 0)
        self.assertRegex(self.conf(other)["SLURM"], "^/home/u/other/place/slurm-26.11.1-")
        self.assertEqual(self.install()[0], 0)
        names = [self.conf(d)["CLUSTER"] for d in (other, self.run_dir)]
        self.assertNotEqual(*names)                                 # two heads of one name would delete each other's pods
        for name in names:
            self.assertRegex(name, "^mio-org-a-[0-9a-f]{6}$")
        for path, says in ((self.dir + "/login/x", "is not in the workspace ORG_A"), (self.root + "/a b", "slurm.conf takes only"), (self.repo, "has other files in it")):
            with self.subTest(path):
                rc, err = self.install(path)
                self.assertEqual(rc, 1)
                self.assertIn(says, err)
        self.assertTrue(os.path.exists(self.repo + "/head/slurm_mio/head.py"))

    def test_in_a_pod(self):
        """There the workspace is the home directory."""
        rc, err = self.install(WORKSPACES="^/none(/(x))$", HOME=self.root, KUBERNETES_SERVICE_HOST="x", COURSE="ORG_A")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.conf()["ONLY_WORKSPACE"], "ORG_A")
        self.assertTrue(re.match("/home/u/slurm-mio-runtime/slurm-", self.conf()["SLURM"]))


if __name__ == "__main__":
    unittest.main()
