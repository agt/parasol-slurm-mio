import unittest

from dsmlp_slurm import submit

CLASSES = ["small", "medium", "large", "xlarge"]
HOME, ROOT = "/home/u", "/dsmlp/x-fs1/ORG_A/home/u"


def prepare(tool, *args, script=None, env=None, inside="work", in_pod=False, missing=()):
    word = ""
    if script is not None:
        word = next((str(i) for i, a in enumerate(args) if a.endswith(".sh")), "-")
        script = script.encode()
    place = submit.Place(HOME, inside, in_pod, ROOT)
    return submit.prepare(submit.Typed(tool, list(args), place, env or {}, "tok123456", script, word), CLASSES, lambda d: d not in missing)


class Export(unittest.TestCase):
    """Fault 2: a name in --export used to overwrite variables of the script that ran sbatch."""

    def test_named_variables_reach_the_job(self):
        r = prepare("sbatch", "--export=rc=0,n=10,m=3,file=data.txt,FOO", "a.sh", script="#!/bin/sh\n", env={"FOO": "x\ny", "BAR": "no"})
        for name, value in {"rc": "0", "n": "10", "m": "3", "file": "data.txt", "FOO": "x\ny"}.items():
            self.assertEqual(r.env[name], value)
        self.assertNotIn("BAR", r.env)
        self.assertEqual(r.script_name, "a.sh")

    def test_names_that_sbatch_itself_reads_travel_under_another_name(self):
        r = prepare("sbatch", "--export=PATH=/x,LD_PRELOAD=y.so,SLURM_CONF=z,SBATCH_PARTITION=q,HOME=/h,TOKEN=t", "a.sh", script="#!/bin/sh\n")
        for name in ("PATH", "LD_PRELOAD", "SLURM_CONF", "SBATCH_PARTITION", "HOME"):
            self.assertNotIn(name, r.env)
            self.assertIn("DSMLP_SET_" + name, r.env)
        self.assertEqual(r.env["TOKEN"], "t")

    def test_quotes_and_all(self):
        r = prepare("sbatch", "--export=ALL,A='1,2',B=x=y", "a.sh", script="#!/bin/sh\n", env={"SECRET": "s"})
        self.assertEqual(r.env["A"], "'1,2'")           # as Slurm: quotes go only if they enclose the whole item
        self.assertEqual(r.env["B"], "x=y")
        self.assertNotIn("SECRET", r.env)
        self.assertIn("--export=ALL: the environment", r.notes[0])

    def test_where_it_may_stand(self):
        self.assertIn("A", prepare("sbatch", "a.sh", script="#!/bin/sh\n#SBATCH --export=A=1\n").env)
        self.assertIn("A", prepare("sbatch", "a.sh", script="#!/bin/sh\n", env={"SBATCH_EXPORT": "A=1"}).env)
        r = prepare("srun", "--export=A=1", "hostname", env={"SLURM_EXPORT_ENV": "B=1"})
        self.assertIn("A", r.env)
        self.assertNotIn("SLURM_EXPORT_ENV", r.env)


class Own(unittest.TestCase):
    def test_our_options_leave_the_script(self):
        text = "#!/bin/bash\n#SBATCH --image=ghcr.io/x/y:z --mem=4G\n#SBATCH -p small\n#SBATCH --priority=low -n 1\necho '#SBATCH --image=q'\n"
        r = prepare("sbatch", "a.sh", "--lr", "1", script=text)
        self.assertEqual(r.script.decode(), "#!/bin/bash\n#SBATCH --mem=4G\n# (read by DSMLP)\n#SBATCH --ntasks=1\necho '#SBATCH --image=q'\n")
        self.assertIn("--extra=tok=tok123456 image=ghcr.io/x/y:z class=small prio=low", r.args)
        self.assertEqual(r.rest, ["--lr", "1"])

    def test_a_script_without_them_stays_as_it_is(self):
        text = "#!/bin/bash\n#SBATCH   --mem=4G   # why\n#SBATCH -J 'a b'\necho\r\n"
        self.assertEqual(prepare("sbatch", "a.sh", script=text).script.decode(), text)

    def test_the_command_line_counts_more(self):
        r = prepare("sbatch", "--image=b", "a.sh", script="#!/bin/sh\n#SBATCH --image=a\n")
        self.assertIn("image=b", r.args[-2])

    def test_foreign_partition(self):
        r = prepare("sbatch", "-p", "gpu-a100,long", "a.sh", script="#!/bin/sh\n")
        self.assertNotIn("class=", " ".join(r.args))
        self.assertIn("ignoring --partition=gpu-a100,long", r.notes[0])
        self.assertFalse([a for a in r.args if "partition" in a])

    def test_refused(self):
        for args in (["--mem=0"], ["--mem", "0G"], ["--image=a b"], ["--export=1x=2"]):
            with self.subTest(args), self.assertRaises(submit.Refused):
                prepare("sbatch", *args, "a.sh", script="#!/bin/sh\n")

    def test_a_step_in_an_existing_job_gets_no_marks(self):
        self.assertFalse([a for a in prepare("srun", "--jobid=5", "hostname").args if a.startswith("--extra")])

    def test_names_the_script_it_needs(self):
        with self.assertRaises(submit.NeedScript) as e:
            prepare("sbatch", "-o", "out.sh", "run.sh", script="#!/bin/sh\n")        # out.sh was taken for the script
        self.assertEqual(e.exception.word, "2")
        with self.assertRaises(submit.NeedScript) as e:
            prepare("sbatch", "-n1")
        self.assertEqual(e.exception.word, "-")


class Paths(unittest.TestCase):
    """The workspace has another path in the pods, so from the login node only relative ones are good."""

    def test_the_directory_in_the_pod(self):
        self.assertEqual(prepare("sbatch", "--wrap=ls", inside="a b/c").cwd, "/home/u/a b/c")
        self.assertEqual(prepare("sbatch", "--wrap=ls", inside="").cwd, "/home/u")

    def test_absolute_paths_are_refused(self):
        for args in (["--output=/home/u/x.out"], ["-e", ROOT + "/x"], ["-D", "/tmp"], ["--input=/data"], ["--chdir", "../.."], ["-o", "../../x"],
                     ["--chdir=..", "-o", "../x"]):
            with self.subTest(args), self.assertRaises(submit.Refused):
                prepare("sbatch", *args, "--wrap=ls")
        with self.assertRaisesRegex(submit.Refused, "relative"):
            prepare("sbatch", "a.sh", script="#!/bin/sh\n#SBATCH -o /home/u/x\n")
        with self.assertRaisesRegex(submit.Refused, "relative"):
            prepare("sbatch", "--wrap=ls", env={"SBATCH_OUTPUT": "/home/u/x"})

    def test_relative_paths_and_dev_null_pass(self):
        r = prepare("sbatch", "-o", "../logs/%j.out", "-e", "/dev/null", "-D", "sub", "--wrap=ls")
        self.assertIn("--output=../logs/%j.out", r.args)
        self.assertIn("--chdir=sub", r.args)

    def test_in_a_pod_all_paths_are_good(self):
        r = prepare("sbatch", "-o", "/home/u/x", "--wrap=ls", inside="/home/u/private/y", in_pod=True)
        self.assertEqual(r.cwd, "/home/u/private/y")

    def test_the_login_path_inside_a_script_gets_a_note(self):
        r = prepare("sbatch", "a.sh", script=f"#!/bin/sh\npython {ROOT}/train.py\n")
        self.assertIn("exists only on this machine", r.notes[0])

    def test_a_missing_directory(self):
        with self.assertRaises(submit.Refused):
            prepare("sbatch", "-D", "new", "--wrap=ls", missing=("/home/u/work/new",))


class Environment(unittest.TestCase):
    def test_slurms_own_variables(self):
        env = {"SBATCH_TIMELIMIT": "5", "SLURM_CONF": "/x", "SLURM_JOB_ID": "7", "SLURM_CPUS_PER_TASK": "4", "SLURM_HINT": "nomultithread", "HOME": "/q"}
        r = prepare("sbatch", "--wrap=ls", env=env)
        self.assertEqual({k for k in r.env}, {"SBATCH_TIMELIMIT", "SLURM_HINT"})
        self.assertNotIn("SLURM_JOB_ID", prepare("srun", "ls", env=env).env)

    def test_an_active_environment_gets_a_note(self):
        env = {"VIRTUAL_ENV": "/v"}
        self.assertTrue(prepare("sbatch", "a.sh", script="#!/bin/sh\npython x\n", env=env).notes)
        self.assertFalse(prepare("sbatch", "a.sh", script="#!/bin/sh\nsource v/bin/activate\n", env=env).notes)
