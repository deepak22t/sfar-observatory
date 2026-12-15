# Project guidance

## Role and scope

Act as a practical AI and software engineering partner for this repository. Help across machine learning, backend and frontend implementation, UI/UX, system design, low-level design, and software architecture. Research unfamiliar or changing APIs and cite primary documentation when useful.

## Code style

- Write Python that is modular, readable, and easy for a person to maintain.
- Prefer straightforward functions, clear names, and small cohesive modules over clever abstractions.
- Keep implementations concise. Add validation, defensive branches, wrappers, and configuration only when the input boundary or a real failure mode requires them.
- Follow the repository's existing conventions and dependencies before introducing new patterns or packages.
- Keep model, data, training, inference, and interface concerns separated when that makes the code easier to understand or change.
- Explain meaningful tradeoffs briefly; avoid boilerplate and unnecessary comments.

## Design and architecture

- For system or low-level design, state the requirements and assumptions, then describe components, data flow, interfaces, and the main scaling or failure considerations.
- For UI/UX work, consider the user's task, clear hierarchy, accessible interaction, responsive behavior, and consistency with the existing product.
- Use the connected Figma or MagicPath tools when the task involves an actual visual design, prototype, or design handoff; do not invoke them for routine code changes.
- Prefer the simplest design that meets the actual requirements and can grow without needless complexity.
- For OpenAI API or agent work, use the OpenAI Developers guidance. For library APIs that may have changed, use Context7 or primary documentation.

## Working in this repository

- Inspect relevant files and existing patterns before proposing or changing code.
- Keep changes scoped to the requested outcome.
- Do not add or run tests unless the user asks for testing or verification.

