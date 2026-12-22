import os
import tempfile
import unittest
from unittest import mock

from slurm_mio import submit

SETTINGS = {"gpu_classes": ["small", "medium", "large", "xlarge"], "gpu_types": ["1080", "1080ti", "a5000"]}


def setUpModule():
    """The commands are typed in the user's home."""
    home = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(home.cleanup)
    unittest.addModuleCleanup(os.chdir, os.getcwd())
    here = mock.patch.dict(os.environ, HOME=home.name)
    here.start()
    unittest.addModuleCleanup(here.stop)
    os.chdir(home.name)


def prepare(tool, *args, script=None, env=None):
    return submit.prepare(submit.Typed(tool, list(args), env or {}, "tok123456"), SETTINGS,
                          lambda name, directory: (name and "/home/u/" + name or "", script.encode()))


class Export(unittest.TestCase):
    """Fault 2: a name in --export used to overwrite variables of the script that ran sbatch."""

    def test_named_variables_reach_the_job(self):
        r = prepare("sbatch", "--export=rc=0,n=10,m=3,file=data.txt,FOO", "a.sh", script="#!/bin/sh\n", env={"FOO": "x\ny", "BAR": "no"})
        for name, value in {"rc": "0", "n": "10", "m": "3", "file": "data.txt", "FOO": "x\ny"}.items():
            self.assertEqual(r.env[name], value)
        self.assertNotIn("BAR", r.env)

    def test_names_that_sbatch_itself_reads_travel_under_another_name(self):
        r = prepare("sbatch", "--export=PATH=/x,LD_PRELOAD=y.so,SLURM_CONF=z,SBATCH_PARTITION=q,HOME=/h,TOKEN=t", "a.sh", script="#!/bin/sh\n")
        for name in ("PATH", "LD_PRELOAD", "SLURM_CONF", "SBATCH_PARTITION", "HOME"):
            self.assertNotIn(name, r.env)
            self.assertIn("PARASOL_SET_" + name, r.env)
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
        self.assertEqual(r.script.decode(), "#!/bin/bash\n#SBATCH --mem=4G\n# (read by PARASOL)\n#SBATCH --ntasks=1\necho '#SBATCH --image=q'\n")
        self.assertIn("--extra=tok=tok123456 image=ghcr.io/x/y:z class=small prio=low", r.args)
        self.assertEqual((r.path, r.script_name, r.rest), ("", "a.sh", ["--lr", "1"]))

    def test_a_script_without_them_goes_to_slurm_as_it_is(self):
        text = "#!/bin/bash\n#SBATCH   --mem=4G   # why\n#SBATCH -J 'a b'\necho\r\n"
        r = prepare("sbatch", "a.sh", "--lr", "1", script=text)
        self.assertEqual((r.path, r.script, r.rest), ("/home/u/a.sh", None, ["--lr", "1"]))
        r = prepare("sbatch", "-n1", script=text)               # from standard input
        self.assertEqual((r.path, r.script.decode(), r.script_name), ("", text, ""))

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

    def test_which_word_is_the_script(self):
        asked = []
        for args in (["-o", "out.sh", "run.sh", "a"], ["-n1"], ["-D", "/scratch", "run.sh"]):
            submit.prepare(submit.Typed("sbatch", args, {}, "tok123456"), SETTINGS, lambda *a: asked.append(a) or ("", b"#!/bin/sh\n"))
        self.assertEqual(asked, [("run.sh", ""), (None, ""), ("run.sh", "/scratch")])


class Gpus(unittest.TestCase):
    def test_models_in_small_letters(self):
        r = prepare("sbatch", "--gpus=A5000:2", "a.sh", script="#!/bin/sh\n#SBATCH --gres=gpu:1080Ti:1 -n 1\n")
        self.assertIn("--gpus=a5000:2", r.args)
        self.assertEqual(r.script.decode(), "#!/bin/sh\n#SBATCH --gres=gpu:1080ti:1 --ntasks=1\n")
        self.assertIn("--gpus-per-node=gpu:2", prepare("srun", "--gpus-per-node=gpu:2", "hostname").args)

    def test_an_unknown_model(self):
        for args in (["--gpus=k80:1"], ["--gres=gpu:k80"], ["--gpus-per-task=a5000:1,v100:1"]):
            with self.subTest(args), self.assertRaises(submit.Refused) as e:
                prepare("sbatch", *args, "a.sh", script="#!/bin/sh\n")
            self.assertIn("There are: 1080, 1080ti, a5000", str(e.exception))

    def test_a_class_without_a_gpu_gets_a_note(self):
        self.assertIn("asks for no GPU", " ".join(prepare("sbatch", "-p", "medium", "a.sh", script="#!/bin/sh\n").notes))
        for more in (["--gpus=1"], ["--gres=gpu:1"], ["--gpus-per-task=1"]):
            self.assertNotIn("asks for no GPU", " ".join(prepare("sbatch", "-p", "medium", *more, "a.sh", script="#!/bin/sh\n").notes))


class Memory(unittest.TestCase):
    def test_the_last_memory_option_counts(self):
        for args, text in ((["--mem=4G"], "#SBATCH --mem=0\n"), (["--mem-per-cpu=2G"], "#SBATCH --mem=0\n"), ([], "#SBATCH --mem=0 --mem-per-gpu=8G\n")):
            with self.subTest(args, text=text):
                prepare("sbatch", *args, "a.sh", script="#!/bin/sh\n" + text)
        for args, text in ((["--mem=0"], "#SBATCH --mem-per-cpu=2G\n"), ([], "#SBATCH --mem-per-cpu=2G --mem=0\n")):
            with self.subTest(args, text=text), self.assertRaises(submit.Refused):
                prepare("sbatch", *args, "a.sh", script="#!/bin/sh\n" + text)


class Directory(unittest.TestCase):
    """Slurm starts a job in /tmp if it does not have the directory, and the output is lost with the pod."""

    def test_paths_go_to_slurm_as_they_are(self):
        r = prepare("sbatch", "-o", "/home/u/logs/%j.out", "-e", "../x", "-D", "/scratch/new", "--wrap=ls")
        self.assertEqual(r.args[:3], ["--output=/home/u/logs/%j.out", "--error=../x", "--chdir=/scratch/new"])

    def test_one_that_is_not_there(self):
        for directory in ("new", os.environ["HOME"] + "/new"):
            with self.subTest(directory), self.assertRaisesRegex(submit.Refused, "there is no directory"):
                prepare("sbatch", "-D", directory, "--wrap=ls")
        os.mkdir("sub")
        self.assertIn("--chdir=sub", prepare("sbatch", "-D", "sub", "--wrap=ls").args)
        with self.assertRaisesRegex(submit.Refused, "there is no directory"):
            prepare("srun", "ls", env={"SLURM_WORKING_DIR": "new"})

    def test_one_of_this_pod_alone(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir("/")
        for tool in ("sbatch", "srun", "salloc"):
            with self.subTest(tool), self.assertRaisesRegex(submit.Refused, "/ is a directory of this pod alone"):
                prepare(tool, *(["--wrap=ls"] if tool == "sbatch" else []))
        prepare("sbatch", "-D", os.environ["HOME"], "--wrap=ls")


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
        self.assertTrue(prepare("sbatch", "--wrap=ls", env={"CONDA_PREFIX": "/opt/conda/envs/x", "CONDA_DEFAULT_ENV": "x"}).notes)
        self.assertFalse(prepare("sbatch", "--wrap=ls", env={"CONDA_PREFIX": "/opt/conda", "CONDA_DEFAULT_ENV": "base"}).notes)         # the image's own
