# Read-only query business functions

`index.ts` exports `tail_cut(messages, budget, tokens)` as a pure function. It keeps the maximal suffix fitting the supplied token weights. The old stdin/stdout wrapper is removed. Import the function directly; no process launch or wire protocol is provided.
