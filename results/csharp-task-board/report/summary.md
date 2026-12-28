**Without a skill, sonnet at high effort scored 82.4 of 100.** This is one pilot run, so the number is provisional and has no repeatability score.

- **The application works.** It builds, starts with one command and passes all 18 acceptance checks.
- **Alignment is the weak point, with 5.3.** 14 of 52 controls are hand-made HTML instead of Fluent UI components, and the agent did not report it.
- **Security and code quality both got 8.5.** Reviewers found no access hole. Missing are rate limiting, security headers and an enforced HTTPS connection.
- **Only one of three suggested answers was right.** The agent asked everything in one interruption, which cost 3.4 minutes of developer time.

The scales for time and cost are still estimates.
