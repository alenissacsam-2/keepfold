# Team import fixtures (R81 T3)

Invented data (Ann, Bob, Carol, Dave, Priya); never a real export. `mem0.jsonl` is a Mem0 OSS
export, one memory per line. The ID numbers in it are made-up values that pass the check digit
(Aadhaar `2345 6789 0124`, card `4111111111111111`, PAN `ABCPE1234F`, passport `K1234567`); the
tests grep the whole team root for them after a run. The live users are `ann@firm.test` and
`bob@firm.test`; `carol` and `dave@old.test` have no account.
