# In-Mission Air Commander (IMAC)

IMAC provides optional in-mission scripted air coordination, without an LLM. Enable it under **Mission Generator → In-Mission Air Commander** and regenerate the mission. BLUE and RED have independent commanders and enable switches. It is off by default.

## Authority and intelligence

Each side needs a live, airborne AWACS with an operating radar, or a live command centre with working power. Command centres do not create contacts: IMAC fuses observations from that side's aircraft and ground/naval sensors. It assumes coalition-wide radio sharing; it does not simulate regional radio coverage between aircraft and command centres. Losing authority releases temporary orders rather than replacing the original missions.

A standalone command centre can provide authority without IADS membership or a radio-antenna link. This does not provide detection: an aircraft, ground radar or naval sensor still needs to observe the hostile aircraft. Explicit power dependencies and definite IADS power failures are respected.

Air tracks come from unit-controller visual, optical, radar and IRST detections and require known range. DCS reports four flags for a currently visible contact, without memory vectors; only after that positional detection is confirmed does IMAC sample its current position and velocity. For a contact no longer visible, IMAC uses only the sensor's last-known position, velocity and timestamp. Observations expire after 30 seconds. It does not sample undetected aircraft, infer their mission from names, or use their exported flight plans to classify them. Bombers, fighters and other broad classes are used only when the detector knows the type. Identified cruise and anti-ship missiles can also trigger interception; other weapons and ground contacts are excluded. Weapon contacts do not provide launcher intelligence. An interceptor's own reports are ignored while assigned, because DCS's `AttackGroup` task itself grants detection of its target.

SAM avoidance uses campaign-known sites, known naval air defences and currently shared Realistic CAS discoveries. Hidden ground units are not sampled before discovery. Ground threat heights are measured above the launcher's MSL elevation, using the same verified ceiling data as AFAC navigation. Unknown ceilings remain unsafe at every height. Batteries shown dark (grey) on the campaign map are excluded for that generated turn, without disabling their independent point defences. Destroyed launchers, missing compatible tracking radars and definite runtime IADS shutdowns also remove threats; ordinary radar silence and autonomous operation alone do not. AFAC navigation uses the same exclusions. Verified mobile transit defences count only while the transit script reports them deployed.

Inactive late-activation units are excluded from flight control, command authority, sensor reports, new air tracks and active SAM envelopes. DCS can report these units as existing and airborne before activation; existence alone is not treated as participation in the mission.

## Decisions

| Flight | Temporary response | Return condition |
| --- | --- | --- |
| BARCAP / TARCAP on station | Nearest available patrol intercepts an approaching bomber/attack aircraft or a threat to a vulnerable friendly flight, including outside the native 50-NM radius | Contact expiry, withdrawal, fuel/ammunition/damage limits, unsafe pursuit, original station end or loss of command |
| Fighter-capable aircraft returning after SPLIT / RACETRACK END | Can reinforce the same interception pool, including against identified cruise and anti-ship missiles | Same safety limits, followed by resumption of the original return route; no new orders during landing approach |
| AWACS, tankers, transports, ferry, attack and DEAD flights | Move to a safe orbit away from closing fighters or nearby unclassified contacts | At least 30 seconds clear of the danger radius plus 10 NM, including the first three minutes of the return leg, with sufficient fuel and time remaining |
| Attack flight before ingress | Hold in a safe area if a known SAM blocks the immediate route and a DEAD/SEAD flight is working nearby or in the same package | Resume when the blocked corridor clears; otherwise recover at BINGO or when all supporting DEAD/SEAD flights are destroyed, cancelled or complete |

One interceptor is assigned per detected hostile group or missile. Assignment considers distance, fuel for the detour and return, air-to-air ammunition, damage, the original station deadline, predicted target movement and terrain/SAM corridors. Maximum intercept range defaults to 120 NM, distance from the patrol anchor to 80 NM, and withdrawal pursuit to 180 seconds. Returning fighters use their position at assignment as the fixed diversion anchor and budget fuel to their original destination. Every intercept also has a 15-minute hard deadline. These are constraints, not a promise to engage every contact inside the outer range.

Returning eligibility uses the aircraft's configured CAP/intercept capabilities. F-16, F/A-18 and F-15EX strike or escort flights can help after their return waypoint. Planned refuelling, BINGO and landing approach block assignments. Active patrols retain their original station deadlines. A patrol in a SAM avoidance orbit can engage aircraft inside its local orbit zone and take a separate IMAC intercept through a clear corridor. When that intercept ends, it returns to the orbit. Missile interception uses a temporary native route with cruise/anti-ship engagement filters at the fighter's current altitude.

Evasion samples several directions, rejects corridors that cross known SAM rings, checks room for the turn and favours increasing separation from all nearby threats. The commander does not move ground units, attack ground targets itself, or order emergency scrambles.

Evasion does not end merely because escaping has stopped the closure. IMAC checks the planned return leg and observed hostile motion before resuming. Its temporary evasion lease can renew while danger persists; native BINGO, station deadlines and loss of command still release it.

An attack holding for DEAD/SEAD can also evade approaching fighters, then resume waiting. Temporary evasion by the supporting flight does not cancel the attack, even if it moves farther away. Waiting has no fixed time limit: it ends at BINGO, when the corridor clears, or when all assigned support flights are destroyed, cancelled or complete. If support ends but the corridor remains unsafe, the attack returns to base. An airborne human DEAD/SEAD flight can provide support without receiving IMAC orders.

## Route and task ownership

Interception and orbit orders are native `ControlledTask` leases pushed above the existing mission. After a hold or evasion before ingress, attack flights with locked arrival times resume at the next waypoint using planned speeds and their remaining native tasks. Ending a lease does not call `popTask`, restart the flight at waypoint one, extend a patrol's station time or repeat completed attack waypoints. Native BINGO behaviour remains enabled. IMAC yields to planned refuelling and the reactive BARCAP refuelling controller. Player/Client groups, including mixed groups, never receive route hooks or orders, but can be protected by AI patrols. Runtime player takeover also releases the lease.

Cancellation uses the final generated recovery waypoints, retaining carrier links and off-map/despawn actions. The recovery search checks known threats and terrain and can add a bounded detour. If it cannot find a corridor, it keeps an existing safe hold, reports the problem and retries; it never substitutes an unchecked direct route. BINGO, player control and loss of command still take precedence. This is not a full terrain-following pathfinder.

Active AFAC and air-assault navigation remain under their existing controllers. Escort and Fighter Sweep flights are exempt from protective fighter evasion by default. Once they reach Join or Sweep Start, IMAC can give them a temporary intercept against the detected fighter threatening an evading member of their package. The escort leash releases its ROE control once the package's native split flag ends the escort task. Fighter-capable aircraft can then be reassigned once they reach their own return waypoint. For manual F10 orders, use **F10 → Other → IMAC → Pause / release flights for manual control** first. Coalition-wide resume and status controls, plus per-flight pause/resume controls, are available. Pausing releases only IMAC's leases.

## Flight control on the live map

Select an aircraft to see its numbered waypoints. **Fit route** frames the aircraft and its entire route. Hover over a waypoint for its name. Repeated visits to the same point share a number badge. The line shows the original DCS plan throughout the mission, including after an IMAC diversion. Click empty map space to clear the selection.

The selected aircraft has a white outline. Other aircraft in its flight use a lighter coalition color. Other flights in the same package use a deeper shade. At low zoom a dashed line connects an offset symbol to its actual position. The DCS camera follows the individual aircraft. Pause and resume still apply to its whole flight. Regenerate the mission to see individual flight members.

In **Ground units**, select a square to highlight the vehicle's group. **Fit group** frames the visible members. Each vehicle has its own marker and camera target, including the individual components of a SAM site. Inactive and destroyed vehicles disappear from the list. Each Realistic CAS report appears as a single square. Regenerate the mission to see individual vehicles.

**Munitions** overlays in-flight weapons on every map layer. The count includes all visible tracks. Arrows mark moving missiles, rockets and torpedoes. Diamonds mark bombs. Hover over a symbol or its label for the type, altitude and launching group. **Labels · Selected** shows weapon labels for the selected group. **Hide enemy units** also hides enemy munitions. Groups represented only by Realistic CAS reports never export weapon tracks.

After two position updates, a solid line extends ahead of each moving aircraft and munition. Longer lines indicate higher horizontal speed. The map uses simulation time and caps the length so fast tracks stay readable at any zoom.

Regenerate the mission to enable this layer. The map tracks up to 512 simultaneous objects reported by DCS shot events. It samples once per second while tracking weapons. Short flights can fall between samples, especially at accelerated speed. Tracks disappear when the object is gone, telemetry goes stale or the mission ends.

Use **Labels** to show all visible units, only the selection or no labels. **Fields** toggles the name or callsign, aircraft type, altitude, Escalation mission, package target and base names. The map remembers these choices between turns. Flight labels use the planned Escalation role, so a DEAD flight still reads **DEAD** when DCS assigns it a SEAD task.

Click a label to select its marker. In crowded areas the map gives the selected label priority and hides overlapping labels. Zoom in or use the object list to select the others. Base names appear only in **All** mode.

**Hide enemy units** removes opposing units and bases from the live map, clears any hidden selection and stops following a hidden unit. It also removes enemies from the object list. This local display filter does not change DCS F10 or the mission's telemetry permissions. When campaign visibility excludes enemies, the filter is locked on.

With Realistic CAS enabled, enemy frontline groups and optional armor groups appear only while BLUE has a valid contact, even with the filter off. The live map shows the last observed position and reported types. It cannot follow these contacts with the camera. Reports disappear on expiry or when telemetry goes stale. The F10 contact marker option is independent. Regenerate the mission to use contact reports on the live map.

Select **DCS F10 · Chart** above **Reset map view** to use the installed terrain's raster chart. Switching back to **Coastlines** keeps the current zoom and selection. The chart option appears when Escalation finds a local chart index. It works offline and needs no camera hook. The first view of a large area can take a few seconds to load.

Zoom in for DCS parking positions in gold and runway centerlines where Escalation has airport geometry. The printed chart fades at close range because its symbols can be offset or oversized. Buildings and statics remain selectable through the live map's object list when mission visibility permits. The chart does not contain the F10 vector layer's building outlines.

Select a BLUE AI flight in **Live map** and click **Pause IMAC**. Wait for **Manual control** before giving orders through F10. The switch releases temporary IMAC orders for that flight. Its normal DCS route and other controllers keep running. **Resume IMAC** allows new assignments. The per-flight setting stays in effect until changed in the map or F10, even if you select another flight.

The map displays the state reported by DCS, including changes made through F10. A coalition pause takes priority and must be cleared in F10. Player flights, inactive groups and flights outside IMAC control have no switch. The controls use the mission's existing local telemetry folder independently of the camera hook. Requests expire eight seconds after the last sample used to issue them. Regenerate older missions to enable the controls.

## Settings and validation

Both commanders and coalition order reports are enabled when IMAC is enabled. The default decision interval is 10 seconds. Intercept range, patrol leash, pursuit time and danger radius are configurable. Holding and evasion use renewable task leases, not mission-cancellation deadlines. AWACS and long-range radars are sampled every cycle; up to 64 other sensors per side rotate fairly. A source processes at most 512 detection entries per pass. Short-lived local-only contacts may be missed between scans. The event history is capped at 128 entries. Native-query errors are rate-limited in the log, and a decision-cycle failure stops automatic command and releases its leases.

**Divert attacks and BARCAPs away from SAM threat rings** is on by default and also applies to TARCAP and returning-fighter interception corridors. **Never divert DEAD/SEAD missions for SAM rings** is on by default and covers DEAD, SEAD, SEAD Escort and SEAD Sweep. Turn it off to allow SAM avoidance for those missions. When SAM avoidance is off, its exemption is checked and disabled. Support-aircraft evasion still chooses SAM-safe routes; terrain and fuel limits remain active.

**Divert flights away from enemy fighters** is a separate, default-on protective-evasion switch. **Never divert Escort or Fighter Sweep away from fighters** is also on by default. When fighter evasion is off, that exemption is checked and disabled; when it is on, the exemption is editable. These settings do not disable native combat tasks or IMAC CAP interception, and the dependencies are enforced during mission generation as well as in the settings dialog.

**Enable BLUE commander** and **Enable RED commander** are independent campaign settings. **Debug messages and decision logging** is off by default. When enabled, the owning coalition sees orders and rejection reasons, limited to four debug messages per minute. Detailed `IMAC|DEBUG|` log entries also include command authority, active-order fuel, waypoint and remaining lease time. Repeated messages and active-order snapshots are throttled to one per minute per flight/topic. Debug is independent of normal order reports. F10 commander status includes the current source of command authority.

**Show OPFOR debug messages on BLUE** is an optional testing aid, off by default. With debug and the RED commander enabled, it mirrors RED decisions, rejection reasons and active-order details to BLUE with a separate eight-message-per-minute limit. BLUE command does not need to be enabled. Routine authority and availability messages stay in the log. Normal order reports remain coalition-only.

**Show out-of-range intercept rejections** is off by default. Enable it under IMAC's Debug settings to show `intercept rejected - contact outside intercept range`, including mirrored OPFOR messages. Hidden range rejections stay in `dcs.log` without using the on-screen message budget. Other rejection reasons remain visible.

Tests execute the production scripts in Lua 5.1 and verify detection, authority, fuel limits, task ownership, geometry, recovery and `.miz` generation. Missile detection/task contracts and returning-fighter eligibility are covered by automated tests; actual missile engagement and returning-fighter diversions still need native DCS observation. Earlier native DCS tests have verified both-side CAP redirection beyond 50 NM, bounded pursuit and return, known-SAM interception limits, vulnerable-AWACS evasion and return, attack holding and resumption, standalone command-centre authority, independent coalition switches, inactive-unit exclusion, F10 controls, native refuelling and carrier landing. Campaign-scale interactions still need observation. IMAC does not change DCS's native engagement or reaction options; its safety buffers are conservative estimates, not a guarantee that native AI will never enter a threat envelope. Logs use the `IMAC|` prefix.

Native task and observation contracts: [unit-controller detection](https://wiki.hoggitworld.com/view/DCS_func_isTargetDetected), [pushed tasks](https://wiki.hoggitworld.com/view/DCS_func_pushTask), [orbit](https://wiki.hoggitworld.com/view/DCS_task_orbit), and [AttackGroup's detection effect](https://wiki.hoggitworld.com/view/DCS_task_attackGroup).
