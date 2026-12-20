import unittest

from dsmlp_slurm import options


class Parse(unittest.TestCase):
    def parse(self, *args, tool="sbatch"):
        o = options.Parser(tool).parse(args)
        return o.given, o.rest

    def test_forms(self):
        self.assertEqual(self.parse("-N2", "-n", "4", "--mem=8G", "--time", "1:00", "-vH", "a.sh", "-x"),
                         ([("nodes", "2"), ("ntasks", "4"), ("mem", "8G"), ("time", "1:00"), ("verbose", None), ("hold", None)], ["a.sh", "-x"]))

    def test_optional_value_only_when_attached(self):
        self.assertEqual(self.parse("--exclusive", "a.sh"), ([("exclusive", None)], ["a.sh"]))
        self.assertEqual(self.parse("--exclusive=user", "a.sh"), ([("exclusive", "user")], ["a.sh"]))

    def test_shortened_names(self):
        self.assertEqual(self.parse("--job=x")[0], [("job-name", "x")])
        with self.assertRaisesRegex(options.OptionError, "ambiguous"):
            self.parse("--mem-=1")

    def test_wait_differs(self):
        self.assertEqual(self.parse("-W", "a.sh"), ([("wait", None)], ["a.sh"]))
        self.assertEqual(self.parse("-W", "5", "hostname", tool="srun"), ([("wait", "5")], ["hostname"]))

    def test_errors(self):
        for args, text in ((["--nope"], "unrecognized"), (["-Y"], "unrecognized"), (["--mem"], "needs a value"), (["--hold=1"], "doesn't take")):
            with self.subTest(args), self.assertRaisesRegex(options.OptionError, text):
                self.parse(*args)

    def test_double_dash(self):
        self.assertEqual(self.parse("-n1", "--", "--odd"), ([("ntasks", "1")], ["--odd"]))


class Script(unittest.TestCase):
    def test_lines_end_at_the_first_command(self):
        text = "#!/bin/bash\n\n#SBATCH -n 2  # two\n # x\n#SBATCH --job-name=\"a b\" -t 5\necho\n#SBATCH --mem=1G\n"
        self.assertEqual(options.script_lines(text), [(2, ["-n", "2"]), (4, ["--job-name=a b", "-t", "5"])])

    def test_words_and_back(self):
        for words in (["--job-name=a b"], ["-o", "it's"], ['--comment="x"'], ["a\\b"], ["--x=#1"]):
            with self.subTest(words):
                self.assertEqual(options.split_line(options.join_line(words)[len("#SBATCH"):]), words)

    def test_hash_inside_a_word_ends_the_line(self):
        self.assertEqual(options.split_line(" --job-name=a#b -n2"), ["--job-name=a"])
