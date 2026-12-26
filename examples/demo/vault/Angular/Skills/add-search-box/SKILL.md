---
name: add-search-box
description: Add a search box to a list page. Use when a task asks for search in the front end.
---
1. Use a reactive form control with `debounceTime(300)` and `distinctUntilChanged()`.
2. Cancel the previous request with `switchMap`.
3. Show a message when nothing is found.
4. Add a component test for typing, clearing and no results.
