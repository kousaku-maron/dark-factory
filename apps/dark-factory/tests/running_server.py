"""The server of the built command, which a test ends together with the calls that it made."""
import os
import select
import subprocess


class Server:
    def __init__(self, program, env, said=subprocess.DEVNULL):
        # The server and its calls inherit `held`. Once the last of them is gone, `ended` is at its end.
        ended, held = os.pipe()
        self.ended = open(ended, "rb")
        try:
            self.process = subprocess.Popen([program, "serve"], env=env, stdout=said, stderr=said, pass_fds=[held])
        finally:
            os.close(held)

    def runs(self):
        return self.process.poll() is None

    def end(self):
        """Returns when the server and its calls have ended, because a call goes on, and writes, after its server is killed.
        Does nothing when they ended already."""
        if self.ended.closed:
            return
        self.process.kill()
        self.process.wait()
        assert select.select([self.ended], [], [], 60)[0], "a call of the killed server still runs"
        self.ended.close()
