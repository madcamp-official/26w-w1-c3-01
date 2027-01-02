// Test repository: allocates memory without bound in several processes.
const { fork } = require('child_process');
if (!process.env.CHILD) { for (let i = 0; i < 3; i++) fork(__filename, [], { env: { ...process.env, CHILD: '1' } }); }
const keep = [];
setInterval(() => { for (let i = 0; i < 8; i++) keep.push(Buffer.alloc(64 * 1024 * 1024, 1)); }, 50);
