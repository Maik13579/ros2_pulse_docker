from pathlib import Path
import subprocess
import unittest


class SetupTests(unittest.TestCase):
    def test_source_is_idempotent_and_registers_completion(self):
        root = Path(__file__).resolve().parents[1]
        script = '''source "$1/setup.bash"
source "$1/setup.bash"
command -v pulse_docker
complete -p pulse_docker
COMP_WORDS=(pulse_docker en)
COMP_CWORD=1
_pulse_docker_complete
printf '%s\n' "${COMPREPLY[@]}"
python3 -c 'import os,sys; assert os.environ["PATH"].split(":").count(sys.argv[1]) == 1' "$1/scripts"
'''
        result = subprocess.run(["bash", "-c", script, "setup-test", str(root)],
                                check=True, text=True, capture_output=True)
        self.assertIn("_pulse_docker_complete", result.stdout)
        self.assertIn("endpoints", result.stdout)


if __name__ == "__main__":
    unittest.main()
