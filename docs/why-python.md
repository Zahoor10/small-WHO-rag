# "Why Python and not JS here?"

Short answer to say out loud, then the longer version if they push.

## The 20-second answer

"The RAG work is Python: LangChain's Python side is the reference implementation,
the retrieval and evaluation tooling I want to talk about is there, and it's the
language I'd be working in on the team. The front end is Next.js because that's
what gives me a real deployed page on Vercel. They run as two services in one
project, one domain, one deploy. The cost is a Python cold start on the first
request after idle and two runtimes in one repo. I measured the dependency tree
at 243 MB against Vercel's 500 MB Python limit, so it fits with room."

## If they ask "why not just do it all in JS?"

"LangChain.js is real and I could have shipped it. I chose Python for three
reasons. One, this is the ecosystem I'd be reviewed in: the splitters, the
evaluation harnesses and most of the worked examples for RAG are Python, so when
I describe a choice I'm describing the mainline, not a port. Two, the team I'm
interviewing with works in Python, so a Python repo is legible to them on day
one. Three, my own other projects are Python, so I can go deep in one language
instead of being shallow in two."

## If they ask "what did that cost you?"

"Two runtimes in one repository, which is one more than I'd like. A Python cold
start on the first request after the function goes idle, maybe a second or two,
which I hide by loading the page before anyone types. And a slower inner loop
than Node because the dependency tree is bigger. I decided those were worth it
for the reasons above, and I kept the boundary clean: the Python service owns
retrieval and generation, the Next.js side owns the page and nothing else."

## If they ask "does it actually fit on Vercel?"

"Yes, and I checked rather than assumed. Vercel's Python runtime takes ASGI apps,
so FastAPI runs there with an `app` entrypoint, and the uncompressed function
limit for Python is 500 MB. I installed the exact stack this app needs
(FastAPI, LangChain, the Google Gen AI integration, langchain-postgres, psycopg
and pgvector) and measured 243 MB of site-packages. The corpus build is a
separate offline script, so poppler and the PDF tooling never enter that bundle."

## If they ask "why not a single Python deploy, Streamlit or Gradio?"

"Because the thing I wanted to show was a deployed product-shaped system, not a
notebook with a web wrapper. A Streamlit page would have hidden the part that
matters: an HTTP API with a contract, a page that calls it, and a build pipeline
that puts the index in a database. Also, Vercel's Python runtime is for functions,
not long-running servers, so the front end has to be something Vercel serves well,
and that's Next.js."

## The one number to remember

243 MB of dependencies, against a 500 MB uncompressed Python function limit.
