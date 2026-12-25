# PyRPL issue triage (updated 2026-12-07)

Source: GitHub, `pyrpl-fpga/pyrpl`, on 2026-12-07. **86 open issues and 14 open pull requests** (121 issues and 9 pull requests at the first triage, 2026-10-01; 69 issues were closed since September).

Branches: `main` is at d40cf803 (#653). `fpga-profiles` is 92 commits ahead and contains all of `main`.

| | Issues |
|---|---:|
| Can be closed now (section 1) | 28 |
| Solved when `fpga-profiles` is merged into `main` (section 2) | 15 |
| Stay open (section 4, and the 22 to-do issues of lneuhaus in section 5) | 43 |

---

## 1. Can be closed now (28)

### Fixed on `main`, or by an old fix (7)

| # | Title | Why it can be closed |
|---|-------|----------------------|
| 371 | NA acquisition broken on Python 3.7 | Fixed in 2019 (3ad70526); Python 3.7 is no longer supported, and CI tests the NA |
| 372 | NA at low frequency: rbw bug | The rbw bug was fixed in 2019 (python3-only branch) |
| 394 | Lockbox `extra_module` not operational | Implemented: an output inserts its extra module (iir, pid or iq) before its PID (`output.py`) |
| 449 | Lockbox AttributeError `tabButton(...).resize` | `main` checks the tab buttons for None (`lockbox_widget.py`), as the reporter proposed |
| 577 | Custom FPGA upload with OS 2.00 | 0.9.9.0 loads the overlay on OS 2 and 3; 0.9.9.2 fixes the image name on OS 2.0 |
| 642 | Input creation bugged on `fpga-profiles` | Fixed on the branch by 98eab649 "fix adding input issues" (2026-10-27, the day it was opened); the bug never reached `main` |
| 648 | AllardKatan's UX changes: submit them as PRs? | Done: PRs 644–647 and 649 merged into `main`, 650 into `fpga-profiles`; the last one, #651, is followed in its PR |

### Answered, or no reply from the reporter (12)

| # | Title | State |
|---|-------|-------|
| 465 | How does autolock work? | Answered 2026-10-22. The answer says "I'm closing this issue", but it is still open |
| 443 | asg and scope on `_FAKE_` | Answered 2026-10-21: the simulated board does not simulate signals |
| 462 | Change the PID gains automatically | Answered 2026-10-21 with links to the verilog and Python code |
| 640 | Synchronizing 2 IQ modules, not the third | Answered 2026-10-21 (`iq1._synchronize(modules=["iq1", "iq2"])`); no reply since |
| 584 | Where is the code of the IQ module? | Answered 2025-10-28 and 2026-09-16 |
| 476 | Lockbox PWM outputs | Asked "were you able to make it work?" on 2026-09-23; no reply. The PWM outputs work on `main` |
| 630 | 0.9.7.0 on OS 1.08: wrong ASG frequency | Advised on 2026-09-15 to move to OS 2.x or 3.x; no reply. The ASG is tested on OS 3 |
| 431 | Error in the scope class (API example) | Answered in 2020 (`voltage_in1`); the API page now uses `voltage_in1` |
| 492 | Relative IQ phase after `synchronize_iqs` | Answered by SamuelDeleglise in 2023 |
| 522 | Changing `iq.frequency` with a trigger | The reporter got their own FPGA image working (2024-10-02). After the merge, the VCO input (`cordic_vco` profile) sets the frequency from a signal, without a custom image |
| 557 | Square wave with random amplitudes | Asked for details on 2025-07-01; no reply |
| 380 | Closing PyRPL with `_clear()` | `p._clear()` works on the current version (the tests and the lockbox notebook use it). A public `close()` is #405 |

### Probably fixed: ask the reporter to retest (1)

| # | Title | State |
|---|-------|-------|
| 486 | Reads occasionally take 300 ms instead of 3 ms | Probably fixed: 0.9.9.0 disabled Nagle's algorithm (`TCP_NODELAY`). Nagle's algorithm combined with delayed ACKs gives stalls of a few hundred ms, especially on Windows. `fpga-profiles` also hardens the monitor server. Ask for a retest with 0.9.9.2; close after 30 days without a reply |

### Old questions with no activity: answer in one line and close (8)

| # | Title | Answer |
|---|-------|--------|
| 375 | PDH locking with the lockbox (2019) | Lock indicator colours and lock point: point to the lockbox section of the API page and to the lock sequence example notebook |
| 407 | 6 error signals and 4 corrections (2020) | Not possible on one board: 2 fast inputs and outputs, 4 slow inputs and 4 PWM outputs |
| 415 | PLL polluted by laser sidebands (2020) | Application question |
| 440 | Slow analog PID (2021) | Application question (slow analog inputs and outputs in a PID) |
| 441 | DIOs and ASG in parallel (2021) | Application question |
| 447 | Triggered acquisition without the GUI (2021) | `scope.single()` or `single_async()` with an external trigger; see the scope docs |
| 450 | Integrated Logic Analyzer (2021) | FPGA debugging question, outside PyRPL |
| 458 | Tune the frequency in the lockbox (2021) | The modulation frequency of the PDH input: answer with the lockbox docs |

---

## 2. Solved when `fpga-profiles` is merged into `main` (15)

Comment with the link to the docs, and close them when the merge (version 1.0) is released.

| # | Title | Solved by |
|---|-------|-----------|
| 488 | Massive FPGA timing violations | The `default` profile meets all timing constraints: pipelined IQ, PID, IIR and PWM; 24-bit IIR with 8 biquads; no PID input filters. Announced in the issue on 2026-09-16 |
| 507 | Derivative term in the PID | `pid_derivative` profile (band-limited derivative; also in the `arithmetic` profile) |
| 509 | 0 Hz beat note: 2-input CORDIC | `cordic` profile: CORDIC phase detector, standalone with two inputs, and in IQ0 and IQ1 |
| 508 | Digital phasor: phase difference of 2 paths | The same CORDIC phase output |
| 461 | NCO output | IQ VCO (`vco_input`, `vco_range`, `vco_on`, `cordic_vco` profile), from the `vco` branch the reporter was given |
| 587 | IN1/IN2 ratio as PID input | `arithmetic` profile: ratio, product and polynomial of two signals. The sum and the difference already work with the PID differential mode |
| 459 | Simple mixer (square wave times a PID output) | `arithmetic` profile: product of the ASG and PID outputs, with `output_direct` |
| 501 | Level trigger to start a PID | Done with the next FPGA images: `rp.trig.pid0.source = "trig_level"` runs the PID while the input of the trigger module is above its threshold, and `"P0"` to `"N7"` while an expansion pin is high |
| 389 | SCPI server | Read-only SCPI server and `SignalPlotter` (`user_guide/scpi_server`) |
| 331 | Longer scope acquisitions | `SignalPlotter` records DSP signals for any duration through the SCPI server, with a gap of about 1 ms every 0.25 s. Gap-free streaming stays in #17 |
| 571 | Which branch has the IIR? | After the merge, `main` has the IIR (`default` and `iir32` profiles). The `modif_fpga_pfd` branch the reporter uses has none. Answer with `user_guide/fpga_profiles` |
| 396 | API page out of date | `api.rst` rewritten: module list per profile, `voltage_in1`, lockbox section |
| 363 | Lockbox API changes | Done on the branch (section 5). It can also be closed now, as #357 was |
| 343 | ASG output not working (read error at 0x40210000) | The 2019 fix (34a3c122 "fixes bug with asg write on particular network setups") never reached `main`: the monitor client still used `socket.send`, which can send only part of the 64 kB ASG table. Fixed on 2026-12-07: `sendall`, complete answers, and an error instead of a hang when the server closes the connection (`test_redpitaya_client.py`) |
| 435 | Network analyzer docs out of date | The example of the `NetworkAnalyzer` docstring used undefined variables, and its `na.stop = 1000` replaced the `stop()` method. Rewritten on 2026-12-07; `test_na.py::test_docstring_example` runs it on the board |

---

## 3. Pull requests (14)

| # | What | Action |
|---|------|--------|
| 634, 636 | CI fixes and the hardware/no-hardware split | Already merged into `fpga-profiles`. GitHub should mark them merged once `main` contains their commits; otherwise close them |
| 610 | FabryPerotAnalogPdh | `FPAnalogPdh` is already on `main` and fixed on `fpga-profiles`: close the PR unless something in it is missing |
| 651 | Spectrum analyzer: harmonic oscillator fit (AllardKatan) | To review; the author was asked to rebase it on `fpga-profiles` |
| 635, and Dependabot 616 617 621 622 632 633 637 641 643 | Dependency bumps | After the merge, update `uv.lock` once and close them; Dependabot also closes the ones the new lock supersedes. Add `groups:` to `.github/dependabot.yml`. **bleach is no longer maintained** (6.4.0 notes) |

---

## 4. Stay open (21, plus the 22 issues of section 5)

### Bugs and docs (5)

| # | Title | State |
|---|-------|-------|
| 493 | ASG generates one extra burst | To reproduce on a board |
| 335 | Custom ASG waveforms | Reported: the waveform setting rewrites `asg.data`. Check, then document it or add a "custom" waveform |
| 376 | ASG software trigger sets the output to 0 briefly | Document it in the ASG docstring, or fix it |
| 365 | `ModuleDictProperties.__repr__` bypassed | To check with `repr(p.lockbox.outputs)` |
| 484 | PID integrator: wrap instead of saturating | The reporter posted their verilog (2024-11); it could become an option of a profile |

### Hardware, calibration and platforms (5)

| # | Title | State |
|---|-------|-------|
| 585 | Inaccurate IN1/IN2 measurements (29 comments) | Linked to #347 |
| 347 | Use the EEPROM calibration data | Also asked in #652 |
| 652 | STEMlab 125-14 PRO Gen 2 Z7020 | Active (2026-12-03). Bitstream on the `GEN_2_PR0_7020` branch. Left: the ±2 V outputs of Gen 2 boards at high impedance (amplitudes doubled), the 50 Ω mode, the calibration |
| 592 | 250-12 boards | Needs a board for the tests, and the control of its relays |
| 521 | macOS distribution | |

### Features (11)

| # | Title | Note |
|---|-------|------|
| 132 | Smooth transitions between lock stages | |
| 256 | Curve viewer improvements | Merge with #262 (section 5) |
| 342 | Lock to any point of an MZI | The CORDIC phase (after the merge) could do it with two signals in quadrature |
| 348 | Error-signal-free locking scheme | |
| 358 | Lockbox UX | |
| 362 | Exception when the board is used by another client (also #274, #339) | Not done: a new connection still kills the server (`killall monitor_server`) |
| 381 | Unwrap phase button in the NA | |
| 391 | Third scope channel | Also asked in #67 |
| 423 | Phase lock of the two ASG channels | `start_phase` exists. Left: start both channels on the same trigger, and document it |
| 429 | New PFD for the PLL | |
| 466 | PyRPL without Qt | |

---

## 5. Issues opened by lneuhaus (checked 2026-12-07)

They are mostly to-do notes from 2016–2019, checked against the code of `fpga-profiles` (commit 2edfdddd).

- **Closed on 2026-12-07:** 67, 357, 404, 248.
- **Done, still open:** 363 (section 2).
- **To do:** the 22 below.

### Small: a few lines or a test

| # | Title | State on `fpga-profiles` and what is left |
|---|-------|-------------------------------------------|
| 288 | PDH input bandwidth does not work | Fixed in 6a9568b0 but never tested. Left: a test that sets the bandwidth of a PDH input and checks `iq.bandwidth` and the measured roll-off |
| 356 | 2^-13 offset of pid.min/max | Overflow fixed (8501a55). Probable cause of the rest: the PID limits use `norm=2**13` (`pid.py:343-344`), the sampler `2**13 - 1` (`sampler.py:94`, `dsp.py:321`), which differ by exactly 2^-13 at full scale. Confirm on a board, align the scales, test min/max exactly |
| 319 | Label "setpoint (unit)" in the sequence | Not started: the label is still "setpoint" |
| 321 | Radio buttons instead of the 3-state "lock on" checkbox | Not started: still a tri-state checkbox (`BoolIgnoreAttributeWidget`) |
| 361 | GainRegister not tested | Not started: `test_registers.py` never checks GainRegister registers |
| 405 | pyrpl.stop() bug | `stop()` only existed on an old branch (662decdd); here there is only the private `_clear()`. Left: a public `close()`, with a test (also asked in #380) |
| 285 | Confusing startup warnings | Several removed in 2017. Left: start PyRPL on a board, list what is still logged, remove the rest |
| 406 | GUI not reopened in its previous state | The dock layout and window position are saved and restored (`pyrpl_widget.py`), but only by a 1 s timer, not on close. Left: reproduce, save on close |

### Medium

| # | Title | State on `fpga-profiles` and what is left |
|---|-------|-------------------------------------------|
| 291 | tutorial.ipynb must be tested | Start page done (`index.rst`, furo theme). The tutorial runs on a board (all cells checked by hand on 2026-12-07, ipykernel 7), but no test runs it. Left: execute it in CI with the runner of the lockbox notebook test (`pyrpl/test_ipython_notebook/notebook_runner.py`) |
| 309 | IIR user experience | Done: selecting a pole/zero no longer recomputes the filter. Left: arrow keys still marked "not working properly yet" (`iir_widget.py`), no ratio plot or legend, default gain still 1 with no automatic gain |
| 281 | before_lock / after_lock steps | A stage can call one lockbox function (`function_call`, e.g. `calibrate_all` or `gain_optimizer.start_when_locked`). Left: real hooks, with arguments, in the GUI, tested |
| 279 | Relock only after a confirmed unlock | Not started: one failed `is_locked()` restarts the sequence at once |
| 359 | Nonlinear setpoint units (relative reflection...) | Not started. The `rel_reflection` option of FabryPerot, which raised AttributeError, was removed until the conversion exists |
| 213 | Fitting functionality | Not started: `CurveDB.fit()` only logs "Not implemented" |
| 262 | Prettify the curve viewer | Layout unchanged since 2017 (merge with #256). The "save params" bug is fixed (`test_curve_viewer.py`) |
| 317 | asg.offset off by 2^-14 | Not started: the offset still shares a register with the amplitude (masked-register workaround), and `test_validate_and_normalize.py` excludes it. Needs an FPGA register change |

### Large: FPGA or protocol work

| # | Title | State on `fpga-profiles` and what is left |
|---|-------|-------------------------------------------|
| 17 | Continuous scope acquisition | The AXI part of the scope is still disabled. `SignalPlotter` (through the SCPI server) records for any length of time, but with about 1 ms gaps every 0.25 s. Left: gap-free streaming to memory (AXI/DMA) |
| 137 | IQ module redesign (FM/AM inputs) | Frequency input done (VCO, `cordic_vco` profile only). Left: an amplitude input; the bandpass and gains are kept (the Fabry-Perot simulator now uses the bandpass) |
| 138 | Split the IIR into two modules | Not started: at most one IIR per profile (`default` 8 biquads 24 bits, `iir32` 14 stages, none elsewhere) |
| 269 | NA 0.35 dB low at small amplitude (rounding) | Not started: the demodulator still uses asymmetric rounding; no test at small amplitude |
| 354 | Asynchronous or grouped reads | Not started: one request per TCP exchange, no `atomic()` grouping |
| 366 | ASG as a look-up table | Not started. Related: the `arithmetic` profile (square, product, ratio) and the simulated cavity of the lockbox tests cover part of the motivation |

---

## 6. Suggested organisation

1. **Milestone `1.0 / fpga-profiles`:** the 15 issues of section 2, closed at the release.
2. **Labels** (in addition to `bug`, `enhancement`, `verilog change`...): `question`, `needs-info`, `fpga-profile`, `lockbox`, `asg`, `na`, `iq`, `pid`, `gui`, `docs`, `hardware-support`, `good first issue`.
3. **GitHub Discussions** for the questions of section 1, and issue templates: a bug report asking for the PyRPL, OS and Python versions and the board; a feature request; a link to Discussions for questions.
4. **Stale policy:** for issues waiting for the reporter, label `needs-info` and close after 30 days without a reply.

After sections 1 and 2, **43 issues** remain open.
