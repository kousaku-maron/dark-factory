"""Every Python process that a test starts loads this, because test-moody-blues.sh puts the folder on PYTHONPATH. It
writes each call of turns.decide to a file of the process in $MOODY_BLUES_DECISIONS: {"facts", "answer"}, one per line.
decision_pairs.py reads them.
"""
import importlib.util
import json
import os
import sys


class Recorder:
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name != "turns":
            return None
        sys.meta_path.remove(cls)
        # test-reads: orca/automations/moody-blues/scripts/
        spec = importlib.util.find_spec("turns")
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            module.decide = recorded(module.decide)
        spec.loader.exec_module = exec_module
        return spec


def recorded(decide):
    def decide_and_record(facts):
        given = json.dumps(facts, ensure_ascii=False)
        answer = decide(facts)
        line = f'{{"facts": {given}, "answer": {json.dumps(answer, ensure_ascii=False)}}}\n'
        if json.loads(line) != {"facts": facts, "answer": answer}:
            raise AssertionError(f"not JSON, or changed by decide: {line}")
        with open(os.path.join(os.environ["MOODY_BLUES_DECISIONS"], f"{os.getpid()}.part"), "a", encoding="utf-8") as f:
            f.write(line)
        return answer
    return decide_and_record


if os.environ.get("MOODY_BLUES_DECISIONS"):
    sys.meta_path.insert(0, Recorder)
