# Escapes

Entities &lt;script&gt;alert(1)&lt;/script&gt; and &lt;img src=x onerror=1&gt; stay as plain text. Link look-alike: \[click\](javascript&#58;alert(1)) and !\[pic\](http://evil.test/p.png?q=secret).

\# not a heading

\- not a list

1\. not numbered

\---

&gt; not a quote, and Metadata: fine, but data&#58;text/html,hi and JaVaScRiPt&#58;x are defused.

Star *and* under_score stay as they are, with \`ticks\` escaped.
