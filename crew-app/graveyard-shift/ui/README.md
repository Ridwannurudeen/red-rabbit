# Graveyard Shift UI page (optional)

React source for one page that shows the latest report and the list of nights. It calls only the read-only tools `latest_report`, `list_nights` and `get_night`. It never starts a drill.

The app works without this page. The agent, the cron and the report do not use it.

## Build

```
cd ui
npm install
npm run build
```

`npm install` fetches packages from the network and `npm run build` writes `ui/dist/index.mjs`. Both are steps for the owner to approve and run. They were not run when this source was written, so the build is untested.

## Status

The page code was written from the App Kit description (an ES module at `ui/dist/index.mjs`, the `@kirocrew/app-sdk` hook `useAppApi`, and a page route). The exact export shape of the entry and the exact methods of `useAppApi` were not available. `src/api.ts` holds the one call to adapt, and `src/index.tsx` holds the one export to adapt, if the scaffold from `kirocrew app init --ui` differs.
