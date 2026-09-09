# TODO

## CLEANUP

- [x] remove Tailwind
- [x] add/improve logging for odic proxy
- [x] clean up client id / config management (ha client id, urls, etc)

## DEPLOYMENT

- [x] automate (semi-automate?) home assistant setup
- [x] refactor for readability
- [x] clean up deploy files organization (separate `deployment` dir)?
- [x] GH Actions workflows for periodic tests (weekly?)
- [x] minimal automation for live HAOS deployment

## FEATURES

- [x] Temp sensor support
- [x] Schedule Master support
  - [x] Email pilots when a preheat is scheduled
- [x] Email pilots when a scheduled heater fails to start (unreachable, no
      response, or drawing no power)
  - [ ] Roll out: verify SPF/DKIM on the sending domain, watch a real evening
        redirected to one address, then clear `HN_REDIRECT_TO`
