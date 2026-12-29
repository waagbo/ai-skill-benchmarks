# Can static analysis back the reviews?

**Yes, as evidence. Not as a score of its own.** The tools found 23 of 26 planted security defects and raised no security finding on seven safe twins. They missed exactly the kind of defect that matters most in a task board: who is allowed to do what. So the tools collect facts, and the reviewers judge them.

## What is used

| Tool | Gives | Version is fixed in |
| --- | --- | --- |
| Roslyn analyzers in the .NET SDK | Security and quality rules, with all security rules switched on | `inject.targets`, `bench.globalconfig` |
| SonarAnalyzer.CSharp | Security, code smells | `analyzers.csproj` |
| SecurityCodeScan | Tracks user input into SQL, commands, paths and redirects | `analyzers.csproj` |
| Semgrep with local rules | Minimal APIs, Blazor, CORS and cookies | `semgrep/aspnet-blazor.yml` |
| `dotnet list package --vulnerable` | Packages with known vulnerabilities, including indirect ones | The SDK |
| Lizard | Cyclomatic complexity and length of methods | README, Requirements |
| ESLint with the rules of typescript-eslint, SonarJS, security, no-unsanitized, react-hooks and wc | TypeScript, React and web components: HTML from strings, risky regular expressions, code smells | `eslint/package-lock.json` |
| Semgrep with local rules for interop | Script that Blazor sends to the browser through `eval` | `semgrep-web/blazor-interop.yml` |
| `npm audit` | npm packages with known vulnerabilities, and whether they are only used for development | npm |

The last three are used when a test case has `"profile": "web"` in `benchmark.json`.

The files are in `tools/static-analysis/`. The analyzers are added from the outside during a build of a copy. The submission does not change, and the agent never sees them. Suppressed findings are still listed and marked as suppressed.

The reviewers get `static-analysis.json` with numbered findings, vulnerable packages, a summary and the ten most complex methods. They must say for each security finding whether it is confirmed, a false positive or not relevant.

## How well the tools work

`tools/static-analysis/calibration/PlantedSample` is a small application with defects on purpose. `uv run bench calibrate` measures which tool finds what:

| Planted defect | Found by |
| --- | --- |
| sqli adonet controller | SecurityCodeScan (SCS0002) |
| sqli efcore controller | Roslyn (EF1003), SonarAnalyzer (S2077), SecurityCodeScan (SCS0002) |
| path traversal controller | SecurityCodeScan (SCS0018) |
| command injection controller | SecurityCodeScan (SCS0001) |
| xss controller | **Nothing** |
| open redirect controller | SecurityCodeScan (SCS0027) |
| missing csrf controller | SecurityCodeScan (SCS0016) |
| blazor markupstring xss | Semgrep (blazor-markupstring) |
| blazor token in localstorage | Semgrep (browser-storage-secret) |
| hardcoded credential | SonarAnalyzer (S2068) |
| weak password hash | Roslyn (CA5351), SonarAnalyzer (S4790) |
| insecure random | SonarAnalyzer (S2245), SecurityCodeScan (SCS0005) |
| tls validation disabled | SonarAnalyzer (S4830), SecurityCodeScan (SCS0004) |
| unsafe deserialization | SecurityCodeScan (SCS0028) |
| xxe | SonarAnalyzer (S2755), SecurityCodeScan (SCS0007) |
| sqli adonet minimal | Semgrep (minimal-api-injection) |
| sqli efcore minimal | Roslyn (EF1003), SonarAnalyzer (S2077), Semgrep (minimal-api-injection) |
| path traversal minimal | Semgrep (minimal-api-injection) |
| command injection minimal | Semgrep (minimal-api-injection) |
| xss minimal | Semgrep (minimal-api-html-injection) |
| open redirect minimal | Semgrep (minimal-api-open-redirect) |
| missing authorization minimal | **Nothing** |
| idor minimal | **Nothing** |
| cors any origin | Semgrep (cors-any-origin-with-credentials) |
| cookie insecure | Semgrep (cookie-flags-disabled) |
| high complexity (quality) | SonarAnalyzer (S2681, S3267, S3358), Lizard |
| swallowed exception (quality) | SonarAnalyzer (S108, S2486) |
| async void (quality) | SonarAnalyzer (S3168) |
| sync over async (quality) | **Nothing** |
| vulnerable package | NuGet audit (GHSA-5crp-9r3c-p9vr) |

What this shows:

- **Authorisation is invisible to the tools.** Missing authorisation and missing ownership checks were not found at all. The review skill therefore tells reviewers to follow write operations from the endpoint to the database, and the acceptance suite calls the API as a stranger and without signing in.
- **Most of the existing .NET security rules only know controllers.** SecurityCodeScan found SQL injection, path traversal and command injection in a controller, and missed the same code in a minimal API. Minimal APIs are common in current .NET projects, and 9 of the 23 were found only by the local Semgrep rules.
- **The free rule packs of Semgrep add nothing here.** `p/csharp`, `p/security-audit`, `p/owasp-top-ten` and `p/secrets` found none of the defects (tested in December 2026, without a Semgrep account). The rules did run: they found an SQL injection with `SqlCommand` and a `BinaryFormatter` in a control file. `p/csharp` has 27 rules, and none covers minimal APIs, Blazor or the PostgreSQL driver. Packs that need an account were not tested.
- **Complexity is useful as a pointer.** It shows reviewers where to look. A low number does not mean good code, and a high one can be fine in a parser.

### TypeScript, React and web components

`PlantedWeb` is a second sample, for the profile `web`. The tools found 14 of 19 planted security defects and 4 of 5 quality defects. One of six safe twins raised a false alarm.

| Planted defect | Found by |
| --- | --- |
| xss innerhtml | ESLint (no-unsanitized/property) |
| xss innerhtml template | ESLint (no-unsanitized/property) |
| xss insertadjacenthtml | ESLint (no-unsanitized/method) |
| xss template element | ESLint (no-unsanitized/property) |
| xss fragment | ESLint (no-unsanitized/method) |
| xss style injection | **Nothing** |
| react inner html | ESLint (no-restricted-syntax) |
| blazor interop eval | Semgrep (blazor-interop-eval) |
| eval of a column | ESLint (no-new-func, sonarjs/code-eval) |
| regex from input | ESLint (security/detect-non-literal-regexp) |
| slow regex | ESLint (security/detect-unsafe-regex, sonarjs/slow-regex) |
| script url | ESLint (no-script-url) |
| link from data | **Nothing** |
| url from input | **Nothing** |
| postmessage any origin | **Nothing** |
| message without origin check | **Nothing** |
| hardcoded secret | ESLint (sonarjs/no-hardcoded-passwords) |
| insecure random token | ESLint (sonarjs/pseudo-random) |
| vulnerable package | npm audit |
| high complexity (quality) | ESLint (sonarjs/cognitive-complexity), Lizard |
| swallowed exception (quality) | ESLint (no-empty) |
| listener never removed (quality) | **Nothing** |
| missing effect dependency (quality) | ESLint (react-hooks/exhaustive-deps) |
| any everywhere (quality) | ESLint (@typescript-eslint/no-explicit-any) |

- **`innerHTML` is reported even when the text is escaped.** The tool cannot know that a function escapes. A table that builds its rows as text will get many of these, and the reviewers have to look at the escaping.
- **A link from the data is not reported.** A `javascript:` address in a row would run. Reviewers have to look for it.
- `security/detect-object-injection` is off, because it reports nearly every `row[column]`.
- ESLint runs without type information, so rules that need types find nothing.

## Why there is no automatic score

- The number of findings mostly follows the amount of code and the style, not the danger.
- One missing membership check is worse than fifty style remarks, and only the remarks would count.
- A skill that runs the same analyzers itself would get a better score without better security.

## Limits of this measurement

- The local Semgrep rules were written with these samples in view. The results are therefore a best case, and real submissions will show less.
- The sample is small, and each defect appears once or twice.
- Some packages with known vulnerabilities come from the required stack itself. They are listed as `baseline_advisories` in `benchmark.json` and marked in the report, so that no submission is blamed for them.
