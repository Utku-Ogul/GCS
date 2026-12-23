// Worker of every() in util.js: timers of a page in the background are slowed down by the browser, those of a worker are not.
onmessage = ({ data }) => setInterval(() => postMessage(0), data);
