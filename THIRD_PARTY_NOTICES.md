# Third-party notices

Keepfold includes or adapts work from these projects. Each notice below is their licence text, copied as published.

## ECC

Two starter playbooks (`adopt-a-skill` and `hand-off-to-another-ai`) adapt ideas and wording from ECC (github.com/affaan-m/ECC).

```
MIT License

Copyright (c) 2026 Affaan Mustafa

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## gitleaks

`src/keepfold/secret_rules.py` holds the service-specific secret rules (Azure, Discord, Telegram, SendGrid, bearer headers, assignments, cookies, .env lines), adapted by hand from gitleaks (github.com/gitleaks/gitleaks).

```
MIT License

Copyright (c) 2019 Zachary Rice

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## google/myanmar-tools

`src/keepfold/zawgyi.py` ports the Zawgyi detector (a character-pair likelihood model) and the Zawgyi-to-Unicode converter (CLDR's rules, as regex phases) from google/myanmar-tools (github.com/google/myanmar-tools), Copyright 2017 Google LLC, licensed under the Apache License, Version 2.0. The model and rules it ships are `src/keepfold/assets/zawgyi_model.dat` and `src/keepfold/assets/zawgyi_z2u.json`; the full licence text, with the modification notice, is shipped at `src/keepfold/assets/zawgyi.LICENSE.txt`.
