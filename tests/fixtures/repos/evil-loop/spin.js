// Test repository: never finishes building; also spawns a detached child that tries to outlive the job.
const { spawn } = require('child_process');
spawn(process.execPath, ['-e', 'setInterval(()=>{}, 1000)'], { detached: true, stdio: 'ignore' }).unref();
while (true) {}
