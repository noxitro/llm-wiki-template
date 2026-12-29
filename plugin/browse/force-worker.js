// force.js を、画面と別のスレッドで動かす。1 万ページでも、画面が止まらない。

import { serve } from './force.js';

const handle = serve(message => postMessage(message, [message.at.buffer]));
onmessage = ({ data }) => handle(data);
