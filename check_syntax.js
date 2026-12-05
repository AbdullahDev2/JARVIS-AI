const fs = require('fs');
const content = fs.readFileSync('jarvis/desktop/main.py', 'utf8');
console.log('desktop/main.py read successfully, length:', content.length);
if (content.includes('_handle_ws_browser_screenshot') && content.includes('browser_screenshot')) {
    console.log('desktop/main.py: browser handler check passed');
} else {
    console.log('desktop/main.py: browser handler check FAILED');
    process.exit(1);
}
