""""module" and "conda" in the shell and in jobs: job/modules, with images that are made up here. Each script runs as slurmd starts it,
with BASH_ENV."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from slurm_mio import conf, settings

HERE = os.path.dirname(os.path.abspath(__file__))
JOB = HERE + "/../job"
IMAGE = {"gcc": "13.3.0", "nvcc": "13.3", "python3": "3.13.13", "cmake": "3.28.3", "micromamba": "2.10.0"}


class Pod(unittest.TestCase):
    def setUp(self):
        """/tmp/slurm is a directory of the test here."""
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.modules = self.dir + "/slurm/modules"
        shutil.copytree(JOB + "/modules", self.modules)
        for directory, _, names in os.walk(self.modules):
            for name in names:
                path = f"{directory}/{name}"
                with open(path) as f:
                    text = f.read().replace("/tmp/slurm", self.dir + "/slurm")
                with open(path, "w") as f:
                    f.write(text)
        for d in ("images", "home", "bin", "work"):
            os.mkdir(f"{self.dir}/{d}")
        os.symlink(self.dir + "/images", self.modules + "/images")
        os.symlink(self.dir + "/home/names", self.modules + "/my-names")
        self.env = {"PATH": f"{self.dir}/bin:/usr/bin:/bin:{self.modules}/bin", "HOME": self.dir + "/home", "PARASOL_IMAGE": "this:1",
                    "BASH_ENV": self.modules + "/bash-env.sh"}
        self.write("slurm/image", self.image("this:1", *(f"command {k} {v}" for k, v in IMAGE.items()), "python torch 2.14.1", "python opencv-python 5.1", "library hdf5", "library fftw3 3.3.10", "mpi openmpi 5.0.10"))

    def write(self, name, text, mode=0o644):
        with open(f"{self.dir}/{name}", "w") as f:
            f.write(text)
            os.fchmod(f.fileno(), mode)

    def program(self, name, text):
        self.write("bin/" + name, "#!/bin/bash\n" + text + "\n", 0o755)

    def image(self, name, *facts):
        return "\n".join([f"image {name}", *facts, "end"]) + "\n"

    def script(self, text, shell="#!/bin/bash", **env):
        """What a job's script does: its status, stdout and stderr."""
        self.write("work/script", f"{shell}\n{text}\n", 0o755)
        r = subprocess.run([self.dir + "/work/script"], env={**self.env, **env}, cwd=self.dir + "/work", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout, r.stderr


class Load(Pod):
    def test_what_is_there(self):
        self.assertEqual(self.script("module purge; module load gcc cuda/13.3.1 Python/3.13 hdf5/ slurm StdEnv/2023; echo $?"), (0, "0\n", ""))

    def test_another_version(self):
        code, _, err = self.script("module load gcc/13.1.0-GCCcore cuda/11.8")
        self.assertEqual((code, err.splitlines()), (0, ["module: note: gcc/13.1.0-GCCcore: this image has gcc 13.3.0", "module: note: cuda/11.8: this image has nvcc 13.3. That is another major version"]))

    def test_the_same_thing_has_many_names(self):
        """All of these are from scripts of other clusters."""
        for means, names in {"gcc 13.3.0": "gcc GCC/9.3.0 gcc-9.3.0 gcc9 lang/gcc/9 GCCcore/11.3.0 gcc-7.2.0-gcc-4.8.5-pqn7o2k gnu12 compiler/gcc/11.2 devtoolset-8 rh/devtoolset/4",
                             "nvcc 13.3": "cuda cuda11.2 cuda/11.7.1-gcc cudatoolkit/21.9 nvidia/cuda/12 centos7.3/lib/cuda/10.0 cuda11.6/toolkit/11.6.0 cuda-11.2",
                             "python3 3.13.13": "python python3.8 Python/3.8.6-GCCcore-10.2.0 python-3.7 cray-python StdEnv/python/3.8",
                             "micromamba 2.10.0": "anaconda3 Anaconda3/2020.02 miniconda3-4.10 conda Miniforge3 mamba/1.4 anaconda3_gpu",
                             "openmpi 5.0.10": "openmpi OpenMPI/4.1.1-GCC-11.2.0 openmpi/gcc/64/1.10.7 mpi/openmpi-x86_64 openmpi4 mpi impi/2021 mvapich2 intelmpi/18.0.2",
                             "gcc 13.3.0 and openmpi 5.0.10": "foss/2021a gompi",
                             "torch 2.14.1": "PyTorch/1.12.1-foss-2021a pytorch-gpu py-torch",
                             "opencv-python 5.1": "OpenCV/4.1.1", "hdf5": "hdf5 HDF5/1.10.7-gompi-2021a phdf5", "fftw3 3.3.10": "FFTW fftw/3.3.8 numlib/FFTW",
                             "cmake 3.28.3": "cmake CMake/3.18.4-GCCcore-10.2.0 devel/CMake/3.15 cmake3"}.items():
            for name in names.split():
                with self.subTest(name):
                    _, _, err = self.script(f"module show {name}")
                    self.assertEqual(re.sub(r", in its place$", "", err.splitlines()[1].split(None, 1)[1]), means)

    def test_what_is_not_there(self):
        self.write("images/theirs_2", self.image("theirs:2", "command R 4.1.2"))
        self.write("images/.site", self.image("theirs:2", "command R 9") + self.image("this:1", "command R 9") + self.image("site:3", "command R", "command samtools") + "image broken:4\ncommand R 1\n")
        code, out, err = self.script("module load gcc R/4.3; echo $? $LOADEDMODULES")
        self.assertEqual((code, out), (0, "1 gcc\n"))
        self.assertEqual(err.splitlines(), ["module: error: R/4.3: this image does not have it (this:1)", "module: theirs:2 has R 4.1.2", "module: site:3 has R",
                                            "module: to run the job in one of these images: sbatch --container=IMAGE"])
        self.assertIn("no other image is known here that has it", self.script("module load julia")[2])
        self.assertIn("A job here cannot start containers itself", self.script("module load singularity/3.8")[2])

    def test_python_2(self):
        for name in "python/2.7.5", "python2", "python2.7":
            self.assertIn("error: " + name, self.script("module load " + name)[2])

    def test_something_in_its_place(self):
        self.assertEqual(self.script("module load impi/2021.4 anaconda3/2021.05")[2].splitlines(),
                         ["module: note: impi/2021.4: this image has openmpi 5.0.10 in its place", "module: note: anaconda3/2021.05: this image has micromamba 2.10.0 in its place"])

    def test_a_script_that_ends_at_the_first_error(self):
        self.assertEqual(self.script("module load gcc; module load R || true; echo on; module load R; echo never", "#!/bin/bash -eu")[:2], (1, "on\n"))

    def test_the_variables(self):
        self.program("nvcc", "")
        self.assertEqual(self.script("module load cuda; echo $CUDA_HOME")[1], self.dir + "\n")
        self.assertEqual(self.script("module load cuda; echo $CUDA_HOME", CUDA_HOME="/mine")[1], "/mine\n")

    def test_the_list(self):
        code, out, err = self.script("module load gcc/13 cuda cmake; module unload cuda; ml python -cmake; module list; module swap gcc hdf5; echo $LOADEDMODULES; module is-loaded hdf5 && echo yes; "
                                     "module is-loaded gcc || echo no; bash -c 'module load gcc; echo $LOADEDMODULES'; module purge; echo \"[$LOADEDMODULES]\"")
        self.assertEqual((code, out), (0, "python:hdf5\nyes\nno\npython:hdf5:gcc\n[]\n"))
        self.assertEqual(err, "Loaded, which changes nothing here:\n  gcc/13\n  python\n")

    def test_what_says_nothing(self):
        self.assertEqual(self.script("module try-load R; echo $?; module -q load R; echo $?; module is-avail R || echo no; module is-avail gcc && echo yes"), (0, "0\n1\nno\nyes\n", ""))

    def test_other_commands(self):
        self.assertIn("there is no \"module lode\" here", self.script("module lode x")[2])
        self.assertIn("module files are not read here", self.script("module use /x")[2])
        self.assertIn("module load NAME", self.script("module help")[2])
        self.assertRegex(self.script("module avail 2>&1 | grep cuda")[1], "^  cuda/13.3\n$")

    def test_spider(self):
        self.write("images/.site", self.image("site:3", "command R 4"))
        self.assertRegex(self.script("module spider R")[2], r"^R:\n  site:3 +R 4\n$")
        self.assertRegex(self.script("module spider")[2], r"  this:1\n  site:3\n")
        code, _, err = self.script("module spider julia")
        self.assertEqual(code, 1)
        self.assertIn("no image that is known here has it", err)

    def test_turned_off(self):
        """Nothing is looked at, not even what this image has, and nothing is said. In /bin/sh, too."""
        os.remove(self.dir + "/slurm/image")
        self.write("slurm/modules/probe.sh", "echo looked >&2; exit 1\n")
        self.write("home/names", "wrong\n")
        script = "module purge; module load R cuda/11.8 && ml julia -gcc && module swap a b && module is-avail R && module is-loaded R && module use /x && module lode && module list && ml && echo \"yes $LOADEDMODULES\""
        for shell in "#!/bin/bash -eu", "#!/bin/sh":
            self.assertEqual(self.script("LOADEDMODULES=x; " + script.replace("&& ml &&", "&&").replace("ml ", "module load "), shell, PARASOL_MODULES="off"), (0, "yes x\n", ""))
        self.assertEqual(self.script("export PARASOL_MODULES=off LOADEDMODULES=x; " + script), (0, "yes x\n", ""))
        self.assertIn("looked", self.script("module load gcc", PARASOL_MODULES="on")[2])

    def test_turned_off_but_asked(self):
        """Who asks what there is gets the truth."""
        self.assertIn("  R: no", self.script("module avail R", PARASOL_MODULES="off")[2])
        self.assertEqual(self.script("module spider R", PARASOL_MODULES="off")[0], 1)
        self.assertIn("PARASOL_MODULES=off", self.script("module help", PARASOL_MODULES="off")[2])

    def test_turned_off_for_good(self):
        self.write("home/names", "* | nothing\n")
        self.assertEqual(self.script("module load R cuda/11.8 lang/julia/1.9 python/2.7 foss/2021a no-such; ml mpi/x; echo $?"), (0, "0\n", ""))

    def test_stdin_is_the_scripts_own(self):
        self.assertEqual(self.script("printf 'a\\nb\\n' | while read -r x; do module load gcc; echo $x; done")[1], "a\nb\n")


class Names(Pod):
    def test_ours_are_all_right(self):
        self.assertEqual(self.script("module names")[0], 0)
        with open(JOB + "/modules/names") as f:
            lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        self.assertGreater(len(lines), 40)
        for line in lines:
            self.assertIn(line.count("|"), (1, 2, 3), line)

    def test_the_users_before_the_sites_before_ours(self):
        self.write("images/.site", "names # ours\nnames mytool labtool | command:cmake\nnames gcc | command:cmake | any-version\nnames cuda | command:nosuch\n" + self.image("x:1"))
        self.write("home/names", "# mine\n\nMyTool/2* | command:micromamba\nMyTool | command:gcc | |\ncuda | nothing\r\nlab-* | python:torch+command:gcc")
        for name, means in {"mytool/1": "gcc 13.3.0", "MyTool/2.1": "micromamba 2.10.0", "labtool": "cmake 3.28.3", "gcc/9": "cmake 3.28.3", "cuda/11": "nothing to do", "lab-x": "torch 2.14.1 and gcc 13.3.0"}.items():
            with self.subTest(name):
                self.assertEqual(self.script(f"module show {name}")[2].splitlines()[1].split(None, 1)[1], means)

    def test_a_line_that_is_wrong(self):
        """It is left out, the others count, and the user hears it."""
        self.write("home/names", "mytool | program:gcc\nother\nr | nothing\n")
        code, _, err = self.script("module load R mytool")
        self.assertEqual(code, 1)
        self.assertIn("note: 2 lines in the lists of names are wrong. To see them: module names\nmodule: error: mytool", err)
        self.assertRegex(self.script("module names")[2], r'error: line 1 of ~/private/.slurm-mio-names is left out: "mytool \| program:gcc". .*\n.*error: line 2 .*"other"')

    def test_patterns_are_not_for_files(self):
        self.write("work/python:opencv-x", "")
        self.assertEqual(self.script("module load opencv"), (0, "", ""))


class Shells(Pod):
    """However a script starts, the function is there, and nothing else has changed."""

    def test_every_bash(self):
        for shell in "#!/bin/bash", "#!/bin/bash -l", "#!/usr/bin/env bash", "#!/bin/bash -eu":
            with self.subTest(shell):
                if shell.endswith("-l") and self.script("type -t module", shell, BASH_ENV="")[1]:
                    self.skipTest("this machine has real modules, and they count")
                self.assertEqual(self.script("module load gcc && ml cmake && echo $LOADEDMODULES", shell)[1], "gcc:cmake\n")

    def test_a_shell_that_does_not_read_bash_env(self):
        code, out, err = self.script("module load gcc/9 && echo yes; module load R || echo no", "#!/bin/sh")
        self.assertEqual((code, out), (0, "yes\nno\n"))
        self.assertIn("note: gcc/9", err)

    def test_an_interactive_shell(self):
        self.assertEqual(self.script("bash --norc -ic 'module load gcc; echo $LOADEDMODULES' 2> /dev/null")[1], "gcc\n")

    def test_the_shell_of_a_salloc(self):
        """salloc starts it through /bin/sh, where dash takes the functions of bash out of the environment."""
        text = conf.slurm_conf({"name": "c", "service": "s", "namespace": "u", "user": "u", "data": "/d", "version": "1"}, settings.load())
        options = re.search('(?m)^InteractiveStepOptions="(.*)"$', text)[1]
        self.program("micromamba", "")
        self.write("bin/srun", '#!/bin/bash -p\nwhile [[ $1 == --* ]]; do shift; done\nexec "$@"\n', 0o755)
        self.write("bin/shell", "#!/bin/bash -p\nexec /bin/bash --norc -ic 'module load gcc; echo $LOADEDMODULES $(type -t ml conda)' 2> /dev/null\n", 0o755)
        r = subprocess.run([shutil.which("dash") or "/bin/sh", "-c", "srun " + options], env={**self.env, "SHELL": self.dir + "/bin/shell"}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.stdout, r.stderr), ("gcc function function\n", ""))

    def test_what_the_image_wants_to_be_read(self):
        self.write("home/its env", "export FROM_IMAGE=1\nfalse")
        for shell in "#!/bin/bash", "#!/bin/bash -e":
            self.assertEqual(self.script("echo $FROM_IMAGE; type -t module", shell, PARASOL_BASH_ENV="$HOME/its env")[1], "1\nfunction\n")

    def test_a_real_module(self):
        self.write("home/lmod", "module() { echo real; }")
        self.assertEqual(self.script("module load R; export -f module; bash -c 'module load R'", PARASOL_BASH_ENV=self.dir + "/home/lmod")[1], "real\nreal\n")

    def test_no_traces(self):
        self.program("micromamba", "")
        look = "compgen -v | grep -vx PIPESTATUS; shopt; set +o"
        before = self.script(look, BASH_ENV="/none", PARASOL_BASH_ENV="")[1].splitlines()
        after = self.script(look, PARASOL_BASH_ENV="")[1].splitlines()
        self.assertEqual(set(after) - set(before), set())

    def test_the_shell_of_the_head(self):
        """client/slurm-mio reads shell.sh. The image's own BASH_ENV goes on counting in what is started there."""
        os.rename(self.modules, self.dir + "/run")
        self.write("home/image-env", "echo from the image")
        env = {**self.env, "PATH": "/usr/bin:/bin", "BASH_ENV": self.dir + "/home/image-env"}
        self.write("work/x", "module load cmake; echo $LOADEDMODULES")
        r = subprocess.run(["/bin/bash", "-pc", f'. {self.dir}/run/shell.sh; module load gcc; echo "$PATH|$LOADEDMODULES"; exec bash {self.dir}/work/x'], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual((r.stdout, r.stderr), (f"/usr/bin:/bin:{self.modules}/bin|gcc\nfrom the image\ngcc:cmake\n", ""))

    def test_the_shell_of_the_head_over_ssh(self):
        """launch.sh -H gives its sessions the environment of the container's first process, as lines. So that one has all that client/slurm-mio
        gives to a session: a job gets it, too. What the image wants to be read counts there, but brings no functions, which have several lines."""
        with open(HERE + "/../client/head.json") as f:
            pod = next(i for i in json.load(f)["items"] if i["kind"] == "Pod")
        os.rename(self.modules, self.dir + "/run")
        os.makedirs(self.dir + "/prefix/bin")
        self.write("prefix/bin/sbatch", "#!/bin/bash\n", 0o755)
        self.write("home/image-env", "echo from the image; f() { :; }; export -f f")
        self.write("bin/initenv", '#!/bin/bash\nexport FROM_INITENV=1\nexec "$@"\n', 0o755)
        self.write("bin/tini", '#!/bin/bash -p\n[[ $1 == -- ]] && exec env -0\n', 0o755)
        places = {"/opt/k8s-support/bin/initenv-createhomedir.sh": "/bin/initenv", "/opt/k8s-support/bin/tini": "/bin/tini", "/run/slurmctld/modules": "/run", "/tmp/slurm": "/slurm", "@SLURM@": "/prefix"}
        command = next(c["command"] for c in pod["spec"]["containers"] if c["name"] == "shell")
        for place, here in places.items():
            command = [word.replace(place, self.dir + here) for word in command]
        image = {"PATH": "/usr/bin:/bin", "HOME": self.dir + "/home", "PARASOL_IMAGE": "this:1", "BASH_ENV": self.dir + "/home/image-env"}
        r = subprocess.run(command, env=image, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stderr, "")
        self.assertNotIn("\n", r.stdout)
        env = dict(pair.split("=", 1) for pair in r.stdout.split("\0") if pair)
        self.assertEqual((env["PATH"], env.get("FROM_INITENV")), (f"{self.dir}/prefix/bin:/usr/bin:/bin:{self.modules}/bin", "1"))
        self.write("work/x", "#!/bin/bash\nmodule load gcc; echo $LOADEDMODULES; type -P sbatch", 0o755)
        r = subprocess.run([self.dir + "/work/x"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.stdout, r.stderr), (f"from the image\ngcc\n{self.dir}/prefix/bin/sbatch\n", ""))


class Conda(Pod):
    HOOK = r'''echo "micromamba $*" >> "$HOME/calls"; [[ $1 != shell ]] || echo 'micromamba() { : "$MAMBA_ROOT_PREFIX"; echo "function $*"; export CONDA_PREFIX=${2:-}; }' '''

    def calls(self):
        with open(self.dir + "/home/calls") as f:
            return f.read().splitlines()

    def test_micromamba(self):
        self.program("micromamba", self.HOOK)
        os.makedirs(self.dir + "/home/.conda/envs/old")
        code, out, _ = self.script('eval "$(conda shell.bash hook)"; conda activate new; source activate old; source deactivate; conda info --base; conda init bash; '
                                   'conda run --no-capture-output -n new x; conda env list; mamba install y', "#!/bin/bash -eu")
        self.assertEqual((code, out.splitlines()), (0, ["function activate new", f"function activate {self.dir}/home/.conda/envs/old", "function deactivate", self.dir + "/home/micromamba"]))
        self.assertEqual(self.calls(), ["micromamba shell hook -s bash", "micromamba run -n new x", "micromamba env list", "micromamba install y"])

    def test_a_real_conda(self):
        """Also one that the script itself puts into the PATH. Its own function takes over, and is asked for once."""
        self.program("micromamba", self.HOOK)
        os.mkdir(self.dir + "/mine")
        self.write("mine/conda", '#!/bin/bash\necho "real $*" >> "$HOME/calls"; [[ $1 != shell.bash ]] || echo \'conda() { echo "hooked $*"; }\'\n', 0o755)
        code, out, _ = self.script(f"PATH={self.dir}/mine:$PATH; conda info; conda activate x; conda activate y; bash -c 'conda activate z'")
        self.assertEqual((code, out), (0, "hooked activate x\nhooked activate y\nhooked activate z\n"))
        self.assertEqual(self.calls(), ["real info", "real shell.bash hook", "real shell.bash hook"])

    def test_neither(self):
        self.assertEqual(self.script("type -t conda || echo none")[1], "none\n")


class Probe(Pod):
    def setUp(self):
        super().setUp()
        os.remove(self.dir + "/slurm/image")
        for name, text in {"gcc": '[[ $1 == -dumpfullversion ]] && echo 9.4.0', "nvcc": "echo 'Cuda compilation tools, release 12.4, V12.4.131'", "mpirun": "echo 'mpirun (Open MPI) 4.1.6'",
                           "R": "echo 'R version 4.1.2 (2021-11-01)'", "java": "echo 'openjdk version \"17.0.1\"' >&2", "clang": "sleep 60", "conda": "exit 1",
                           "python3": f"echo {self.dir}/lib/x-packages"}.items():
            self.program(name, text)
        with open(self.modules + "/probe.sh") as f:             # 10 seconds are long for a test
            text = f.read().replace("timeout 10", "timeout 1")
        self.write("slurm/modules/probe.sh", text)
        self.write("bin/no-program", "", 0o644)
        for name in ("Torch_Geo.x-2.0.dist-info", "PyYAML-6.0.1.dist-info", "old-1.2-py3.8.egg-info"):
            os.makedirs(f"{self.dir}/lib/x-packages/{name}")

    def probe(self, *args, **env):
        r = subprocess.run(["/bin/bash", "-p", self.modules + "/probe.sh", *args], env={**self.env, "PATH": f"{self.dir}/bin:/usr/bin:/bin:{self.modules}/bin", **env}, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout.splitlines()

    def test_the_facts(self):
        facts = self.probe()
        for fact in ("command gcc 9.4.0", "command nvcc 12.4", "command R 4.1.2", "command java 17.0.1", "command clang", "command conda", "mpi openmpi 4.1.6", "python torch-geo-x 2.0", "python pyyaml 6.0.1", "python old 1.2"):
            self.assertIn(fact, facts)
        self.assertNotIn("command no-program", facts)
        self.assertNotIn("command module", facts)               # that is ours, and not the image's
        self.assertEqual((facts[-1], facts.count("end")), ("end", 1))

    def test_it_can_be_given_as_text(self):
        """That is how client/slurm-mio-survey runs it."""
        with open(JOB + "/modules/probe.sh") as f:
            r = subprocess.run(["/bin/bash", "-p", "-c", f.read()], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
        self.assertIn("\ncommand bash\n", r.stdout)
        self.assertTrue(r.stdout.endswith("\nend\n"))

    def test_kept_for_the_other_jobs(self):
        self.probe("--keep", PARASOL_IMAGE="ghcr.io/a/b:1")
        path = self.dir + "/images/ghcr.io_a_b:1"
        with open(path) as f, open(self.dir + "/slurm/image") as g:
            text = f.read()
            self.assertEqual(text, g.read())
        self.assertTrue(text.startswith("image ghcr.io/a/b:1\n"))
        before = os.stat(path).st_ino
        self.probe("--keep", PARASOL_IMAGE="ghcr.io/a/b:1")
        self.assertEqual(os.stat(path).st_ino, before)          # the same again is not written
        self.program("gcc", "echo 10.0.0")
        self.probe("--keep", PARASOL_IMAGE="ghcr.io/a/b:1")
        self.assertNotEqual(os.stat(path).st_ino, before)
        self.assertEqual(os.listdir(self.dir + "/images"), ["ghcr.io_a_b:1"])
        self.assertEqual(sorted(os.listdir(self.dir + "/slurm")), ["image", "modules"])

    def test_module_looks_itself_if_nobody_has_yet(self):
        self.assertEqual(self.script("module load gcc/9 cuda/12"), (0, "", ""))

    def test_a_directory_that_cannot_be_written(self):
        """The disk is full, or the user has changed something. This job still knows its image."""
        os.remove(self.modules + "/images")
        self.assertEqual(self.script("module load gcc/9"), (0, "", ""))


class AnotherImage(Pod):
    def test_a_small_job(self):
        self.program("srun", 'printf "%s\\n" "$@" > "$HOME/srun"; echo its output')
        code, out, err = self.script("module probe x/y:1")
        self.assertEqual((code, out, err), (0, "", "its output\n"))
        with open(self.dir + "/home/srun") as f:
            words = f.read().splitlines()
        self.assertIn("--container=x/y:1", words)
        self.assertEqual(words[-5:], ["/bin/bash", "-p", self.modules + "/module.sh", "module", "avail"])

    def test_where_it_cannot_be(self):
        self.assertIn("only in the shell of slurm-mio", self.script("module probe x", SLURM_JOB_ID="7")[2])
        self.program("srun", "exit 1")
        self.assertEqual(self.script("module probe x")[0], 1)


class NodeEntry(Pod):
    def test_what_the_job_starts_with(self):
        """The lines of node-entry.sh that bring this into a job's pod, whose image has a BASH_ENV of its own."""
        with open(JOB + "/node-entry.sh") as f:
            lines = [line for line in f.read().replace("/tmp/slurm", self.dir + "/pod").splitlines() if line.startswith(("cp -R", "env -0"))]
        self.assertEqual(len(lines), 2)
        os.mkdir(self.dir + "/pod")
        subprocess.run(["/bin/bash", "-pc", f"here={JOB}; DATA={self.dir}\n" + "\n".join(lines)], env={**self.env, "PATH": "/p:/usr/bin:/bin", "BASH_ENV": "/etc/bash.bashrc"}, stdin=subprocess.DEVNULL, check=True)
        with open(self.dir + "/pod/pod.env") as f:
            env = dict(pair.split("=", 1) for pair in f.read().split("\0") if pair)
        self.assertEqual((env["PATH"], env["BASH_ENV"], env["PARASOL_BASH_ENV"]), (f"/p:/usr/bin:/bin:{self.dir}/pod/modules/bin", self.dir + "/pod/modules/bash-env.sh", "/etc/bash.bashrc"))
        self.assertTrue(os.path.exists(env["BASH_ENV"]))
        self.assertTrue(os.path.samefile(self.dir + "/pod/modules/images", self.dir + "/images"))
        self.assertEqual(os.readlink(self.dir + "/pod/modules/my-names"), self.dir + "/home/private/.slurm-mio-names")


if __name__ == "__main__":
    unittest.main()
