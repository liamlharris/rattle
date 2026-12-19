- Start date: 2026-12-19
- RFC PR: #75
- Tracking issue: #26

# Summary

This is the design note for step 1 of [issue #26](https://github.com/open-rattles/rattle/issues/26): calling proved Rattle code from Python as a CPython extension module built on the stable ABI (`abi3`), so one wheel runs on every supported Python 3.x. It settles what a contract means at a Python boundary, restates the OS model for a shared object loaded into a process Rattle did not start, and sketches the `abi3` binding generator and the wheel platforms. It does not change the trusted base, and it does not touch a file upstream owns.

The export mechanism already exists: `#[unsafe(no_mangle)] pub extern "C" fn` exports a function, and a crate with exports and no `main` builds as a shared object ([`rattle/compiler/backend/abi/ffi/README.md`](../rattle/compiler/backend/abi/ffi/README.md), *A library*). What is missing is the contract story at the boundary and the packaging. The binding checks each precondition it can before the call, so a violation surfaces as a Python exception rather than undefined behavior or an abort; the proof covers the Rattle function given arguments that meet its contract; Python and the interpreter are trusted. Everything the proof cannot cover is a numbered hypothesis (H1 to H8).

Steps 3 and 4 of #26, the `torch.library` operator and the StableHLO path with #24, are sketched at the end of the reference section but are left to their own notes.

# Motivation

Issue #26 asks to "use proved Rattle code from Python and inside PyTorch models." The issue body says Rattle "calls C (FFI, with declared contracts as axioms) but doesn't export functions for C to call." The second half of that is out of date, and the correction changes what step 1 has to design. Verified against the tree:

| Claim in #26 | What the source says |
|---|---|
| Rattle doesn't export functions for C to call | It does. `#[unsafe(no_mangle)] pub extern "C" fn` exports one, and a crate with exports and no `main` is a *library* whose image is "any executable, or any shared object that stays loaded" ([`ffi/README.md`](../rattle/compiler/backend/abi/ffi/README.md#a-library)). `rattle/tests/ffi/library` is such a library, and in `rattle/tests/ffi/called` the C file `callers.c` calls the exported functions. |
| A CPython extension is a shared object loaded into a process Rattle doesn't control, so the OS model must be restated | Correct, and the *ffi* README already gives the library rules to build on rather than re-derive: a shared object must stay loaded (link with `-z nodelete`); each shared object has its own heap, so free through the one that allocated it; a library starts first among the constructors in its image's `.init_array`; it takes its sizes only from the link and leaves `SIGPIPE` alone ([`ffi/README.md`](../rattle/compiler/backend/abi/ffi/README.md#a-library)). |
| The binding checks preconditions at the boundary; Python and the interpreter are trusted | This is the gap the note has to fill. Today "nothing checks that foreign code meets its `requires`, passes valid values that meet their types' invariants, or keeps the default float mode" ([`ffi/README.md#what-is-proved`](../rattle/compiler/backend/abi/ffi/README.md#what-is-proved)). A CPython binding is where that check goes. |

So what is missing is not the export mechanism but:

- **(a)** a statement of what a contract means at a Python boundary: preconditions checked at the boundary, the proof covering the function given arguments that meet its contract, Python and the interpreter trusted;
- **(b)** a restatement of the OS-model assumptions for a shared object loaded into CPython, building on the library rules above;
- **(c)** an `abi3` binding generator;
- **(d)** wheels on the ROADMAP platforms.

Why now: the platform rows in [ROADMAP.md](../ROADMAP.md) already place "Python and PyTorch" at assurance level **A1**, "the program, down to its MIR; the backend or host runtime is trusted," with the example "iOS libraries, Python wheels, PTX, SPIR-V, StableHLO." The design question is settled in the abstract; what is not settled is how a Rattle function crosses into a process it does not control and what the caller can rely on. That is the note's job.

A note on the assurance level. A program that foreign code calls into needs `proved = False` ([`rattle/docs/GUIDE.md`](../rattle/docs/GUIDE.md), *What is missing*); `rattle_join` always makes an unproved build and checks no proof ([`rattle/docs/THREAT_MODEL_DETAILS.md`](../rattle/docs/THREAT_MODEL_DETAILS.md)); and a verdict with axioms refuses an `extern "C" fn` ([`ffi/README.md`](../rattle/compiler/backend/abi/ffi/README.md#what-is-proved)). So a Rattle library has **no executable-level theorem today**. That matches A1: the guarantee is the function's contract proved down to MIR, with the backend and the host trusted. This note does not claim more.

# Guide-level explanation

Assume the wheel is already built. A user installs it and writes:

```python
import numpy as np
import fast

a = np.ones(3, dtype=np.float32)
b = np.ones(3, dtype=np.float32)

fast.dot(a, b)                        # 3.0
fast.dot(a, np.ones(4, dtype=np.float32))  # ValueError: length mismatch
```

`fast` is a CPython extension module. `fast.dot` is a Rattle function exported as a C ABI symbol and wrapped by a generated binding. The user sees ordinary Python: NumPy arrays go in, a Python float comes out, and a bad argument raises a Python exception.

The Rattle source behind it:

```rattle
#![never_panics]

/// Dot product of two f32 buffers. The lengths must agree; the generated
/// binding checks that at the boundary and raises ValueError if they do not.
#[unsafe(no_mangle)]
pub extern "C" fn dot(a: &[f32], b: &[f32]) -> f32
    requires { length a.now ≡ length b.now }
    ensures { result ≡ specs.dot a b }
{ .. }
```

The clause uses the operators [`REFERENCE.md`](../rattle/docs/REFERENCE.md) documents (`≡` for equality, `×` for "and", `⊎` for "or"); `length a.now` is the clause form of `a.len()` ([`skills/rattle/SKILL.md`](../skills/rattle/SKILL.md), *How clauses see values*). `specs.dot` is the author's spec. Whether the default tactic carries a float `ensures` is settled in step 2, not here. The export shape is the one the repository already uses in `rattle/tests/ffi/called`.

The build is one command, `rattle pyext`, which compiles the crate as a library, generates the binding, and links a shared object named for the module. The packaging step is sketched in the reference section; the platform table below is the commitment.

What a user can rely on, in plain terms:

| Situation | Result |
|---|---|
| Right types, buffers valid, lengths equal | The function meets its `ensures` and never panics |
| Wrong type, wrong dtype, non-contiguous, read-only `&mut`, aliased `&mut`, length mismatch | `TypeError` or `ValueError` raised by the binding before Rattle runs |
| Another thread writes the buffer during the call | Not covered; it is hypothesis H4 |
| `fast` loaded twice, or unusual float settings | See H1 to H8 |

# Reference-level explanation

## 1. What a contract means at a Python boundary

Two sentences to hold onto: the proof covers the Rattle function given arguments that meet its contract, and the binding checks those preconditions at the boundary. Python and the interpreter are trusted; the generated binding is the one piece of new code between them (T1).

Every function exported for Python must be `never_panics`, and `total` if it can, because a panic ends the process ([`ffi/README.md`](../rattle/compiler/backend/abi/ffi/README.md#callbacks-and-exports)) and would kill the interpreter with no traceback.

**How a violation surfaces.** A violated precondition raises a Python exception, `TypeError` for a wrong type and `ValueError` for a bad value or length, and never aborts or panics. An abort or a panic ends the process and loses the user's session; an exception is catchable and leaves it intact. Exception is therefore the default and the only mechanism v1 offers. This fills the gap the *ffi* README names: nothing checks that foreign code meets an export's `requires`, so the binding is where that check lives.

**Cost.** The binding checks preconditions on every call. For the ones decidable from the signature and the C ABI, types, dtypes, buffer validity and writability, alignment, aliasing, length bounds, scalar ranges, this is O(1) per scalar argument and a fixed number of address-range comparisons, with no buffer traversal. Checking an arbitrary AnTT proposition would need an executable reading of it, and that reader would join the trusted base, so v1 does not.

**Scope.** v1's binding checks the preconditions the signature and ABI make decidable. A richer value-level `requires` is the author's responsibility: make the function total, or report the bad case through its result. Whether the generator should later check a declared subset of AnTT propositions, and what that would cost the trusted base, is an unresolved question.

## 2. The binding generator

The generator reads the exported functions of a crate and emits one CPython extension module per crate. Input is the crate's export list with each function's signature and clauses; output is a C file that parses arguments through the limited CPython API, checks preconditions, converts, calls the exported symbol, converts the result, and on a violated precondition raises before the call. The module is built against `Py_LIMITED_API` (abi3), so one wheel works across Python 3.x versions.

Type mapping, first cut:

| Rattle type | Python side |
|---|---|
| `bool`, integer types, `f32`, `f64` (arguments and results) | `bool`, `int` (range checked, `OverflowError`), `float` |
| `&[T]`, `&mut [T]` for numeric `T`; `&T`, `&mut T` out-parameters | A PEP 3118 buffer: `bytes`-like, `array.array`, NumPy. `&mut` needs writable, C-contiguous, matching itemsize and format |

The generator does not infer aliasing or buffer lifetime from the contract; it enforces what the ABI carries. Two rules keep the boundary honest:

- **No allocation crossing.** Outputs are caller-allocated, never returned by Rattle. Each shared object has its own heap, and "nothing catches a free through another" ([`ffi/README.md`](../rattle/compiler/backend/abi/ffi/README.md#a-library)), so a pointer allocated on one side must not be freed on the other. The binding allocates any scratch on its own side.
- **Float environment.** Nothing checks that foreign code "keeps the default float mode: round to nearest, with subnormals and no traps" ([`ffi/README.md#what-is-proved`](../rattle/compiler/backend/abi/ffi/README.md#what-is-proved)). Extensions and PyTorch (`torch.set_flush_denormal`) can change MXCSR, so the generated entry saves the control state, sets the default, and restores it on return.

## 3. What the export compiles to, and how it is loaded

The exported function becomes a C ABI symbol in the library image, under the name given by `#[unsafe(no_mangle)]` or `#[unsafe(export_name = "..")]`. The library rules from [`ffi/README.md#a-library`](../rattle/compiler/backend/abi/ffi/README.md#a-library) apply, and the note builds on them rather than restating them:

| Library rule (ffi README) | Consequence for a CPython extension |
|---|---|
| A shared object has to stay loaded, so link with `-z nodelete` | The wheel's `.so` must be linked `-z nodelete`; a `dlclose` that unmaps it would take the exported symbols with it |
| Each shared object has its own heap; free through the one that allocated it | No allocation crosses the boundary (see §2) |
| A library starts first among the constructors in its image's `.init_array` | Module init runs there; a call that arrives earlier panics, so the binding must not be entered before init |
| A library has no arguments or environment, takes its sizes only from the link, and leaves `SIGPIPE` alone | CPython owns argv, env and signal handling; the extension reads none of them from Rattle and does not touch `SIGPIPE` (relevant to H3) |
| Only a crate with `main` gets the default allocator | A library that uses `std` marks a `#[global_allocator]`, as `rattle/tests/ffi/library` does |

Threads and stacks follow the same section: foreign code may call Rattle on any thread, a call that does not come on one of Rattle's stacks borrows one of the default size, and each call must return on the thread that made it. A GIL-holding call that blocks the interpreter is a cost, not a soundness break, and is left to step 2 to measure.

## 4. Packaging: wheels per the ROADMAP platform rows

One source crate, one generator, one wheel per platform. The platform commitment follows the rows of [ROADMAP.md](../ROADMAP.md):

| Platform | Wheel tag | Assurance |
|---|---|---|
| Linux x86-64 | `manylinux_2_17_x86_64` | A3 today; Tier 1 once gates go green (#5) |
| Linux ARM64 | `manylinux_2_17_aarch64` | A3 via S3 to S7 (#1, #21) |
| Linux, musl | `musllinux_1_1_x86_64`, `musllinux_1_1_aarch64` | as the glibc rows |
| macOS arm64 | `macosx_11_0_arm64` | A2 on macOS; A1 for iOS libraries (#15) |
| Windows x86-64 | `win_amd64` | A2 (#16) |
| Windows ARM64 | `win_arm64` | A2 (#16) |

The issue says the wheels follow these platform rows. The ROADMAP's own Python row places the wheel at A1, "the program, down to its MIR; the backend or host runtime is trusted," since a wheel runs inside CPython, a host runtime Rattle does not control.

The build flow mirrors maturin's, one command from crate to wheel, but the output is a Rattle-built shared object, not a Rust `cdylib`. The "static, libc-free" framing in #26 is not stated anywhere I could find in the repository, so this note takes it as given and does not build on it; the wheel rows above are the verified commitment.

## 5. Sketch: the rest of #26, after acceptance

These are out of scope for this note and are sketched only to show the path after acceptance.

- **`torch.library` custom operator (step 3).** The same exported symbol registers as a PyTorch operator through `torch.library`, CPU first, with GPU kernels from #22 later. The operator reuses the boundary rules of §1 to §3; the tensor type would cross as a DLPack capsule, which is the standard struct for handing tensors between frameworks without copying.
- **StableHLO (step 4, with #24).** `torch.export` with PyTorch/XLA produces StableHLO; the StableHLO model from #24 can state and check facts about a PyTorch model's graph, and a Rattle backend can emit StableHLO that PyTorch/XLA runs. This is a separate design note.

# Soundness and the trusted base

The trusted base today is the x86-64 machine model, the Rattle front end and backend, and the proof machinery, listed in [`.github/CODEOWNERS`](../.github/CODEOWNERS) and governed by [`rattle/docs/THREAT_MODEL.md`](../rattle/docs/THREAT_MODEL.md). This note adds no new entry to that list. It adds one piece of trusted code per wheel, the generated binding, and it restates the OS model for a setting the threat model does not describe: a shared object loaded into a process Rattle did not start.

**Restating the OS model for a CPython host.** [`THREAT_MODEL.md`](../rattle/docs/THREAT_MODEL.md) assumes "no other process modifies the program's memory" and "the process only receives certain signals, such as `SIGKILL` and the ones that it subscribes to." Inside CPython those assumptions change shape:

| Threat-model assumption | In a CPython extension |
|---|---|
| Nobody else writes our memory | True for other processes, but the interpreter and any loaded extension share the address space. Another extension, a C library, or a thread can write the buffer a Rattle call is reading. This is hypothesis H4, not a proved property |
| Which signals we get | CPython installs handlers for its own use; the library rule "leaves `SIGPIPE` alone" means Rattle does not manage it. A signal that arrives mid-call can interrupt a Rattle frame. Hypothesis H3 |
| The process is ours to start | It is not. CPython owns the stack, the float environment, the allocator choice, and the module load order. The binding must not assume any of them |
| One library per image | The *ffi* README holds: an image holds one library. Two wheels that each load a Rattle library are two images, and each has its own heap |

**Hypotheses this note adds.** Each is a statement the binding and the host make that the proof does not cover. They are the honest boundary of the guarantee.

- **H1, module load.** The module is loaded once, or loaded twice in isolation. A double load that shares Rattle state is not supported.
- **H2, the binding is correct.** The generated C is correct, including its precondition checks, and is trusted code (T1). A bug here can let a call through that violates a precondition, or raise one it should not.
- **H3, signals.** Signal delivery does not corrupt a Rattle frame mid-call. CPython and the library rules govern this; Rattle does not.
- **H4, memory isolation.** No other thread or extension writes a buffer a Rattle call is reading during the call. The caller must hold the buffer stable, as with any C API.
- **H5, float environment.** The binding sets the default float mode on entry and restores it on exit (§2).
- **H6, no allocation crossing.** Pointers do not cross the boundary to be freed on the other side (§2).
- **H7, the host runtime.** The CPython runtime and the backend that lowered MIR to the shared object are trusted, exactly as A1 states.
- **H8, single image per wheel.** Each wheel bundles one Rattle library image.

**Why a false proof cannot pass.** The crate's functions are still checked against their contracts by the existing machinery; this note adds no axiom and no `--unproved` path. A bug in the binding can let a call through that violates a precondition it was meant to check, or raise one it should not. That is why the binding is trusted code (T1) and a hypothesis (H2), and why v1 limits it to preconditions decidable from the signature rather than an executable reading of AnTT. The guarantee for a wheel is A1, "the program, down to its MIR; the backend or host runtime is trusted," and no more.

# Drawbacks

- The binding is new trusted code per wheel. Every exported function grows a generated C surface that must be correct, and a bug in it is a soundness-adjacent bug (H2).
- v1 checks only the preconditions decidable from the signature. Richer value-level `requires` are the author's responsibility, which pushes work back onto the library author.
- A caller who loads the exported symbol directly with `ctypes` bypasses the binding's checks; the contract is enforced only on the generated path.
- The "static, libc-free" framing in #26 is not verified in the repository, so the wheel rows rest on the ROADMAP platform commitments alone.
- Two wheels that each load a Rattle library are two images with separate heaps, which rules out sharing proved state across wheels.

# Alternatives

| Alternative | Why not |
|---|---|
| Check arbitrary `requires` at the boundary | Needs an AnTT-to-C reader in the trusted base. v1 limits boundary checks to what the signature and ABI make decidable (§1) |
| Write the CPython glue by hand in Rattle | Rattle cannot call the CPython C API with the lifetime and reference-count discipline the API needs without an unsafe surface this note is trying to confine to the generator |
| Use cffi or ctypes only, no generator | Works, but loses the `abi3` single-wheel story and the contract-checked boundary; it is the fallback for a quick prototype, not the design |
| Emit Rust and use PyO3 | Out of scope: this fork is Rattle, and the point is to bind Rattle's own exports, not to reimplement them in Rust |
| Embed Python in Rattle (PyO3's other direction) | Useful later, but it inverts the trust: Rattle would own the interpreter. Step 1 keeps Python in charge |

# Prior art

The table below reuses the one in the issue body and adds only what I am confident exists.

| Project | What it does | What we take from it |
|---|---|---|
| PyO3 | `#[pyfunction]` / `#[pymodule]` attributes generate CPython bindings; also embeds Python in Rust | The shape of the binding generator, and its `abi3` support |
| maturin | Builds and uploads wheels for every platform from a Rust crate | The packaging flow: one command from crate to PyPI |
| rust-numpy | Borrows NumPy arrays without copying | How to state, in a contract, that an array is borrowed and not aliased |
| tch-rs | Rust bindings to libtorch | Calling PyTorch from Rattle, the other direction |
| DLPack | The standard struct for handing tensors between frameworks without copying | The boundary type for PyTorch tensors (CPU and CUDA) |
| cffi / ctypes | Call C from Python without a compiled per-function binding | The fallback path for a prototype; not the design, because it loses `abi3` and the checked boundary |

# Unresolved questions

1. How far should boundary enforcement go: only what the signature and ABI make decidable, or a declared subset of AnTT propositions, and what would an executable reading of those cost the trusted base?
2. Should the generator check a declared subset of AnTT `requires` sooner, and if so which fragment is cheap enough to stay out of the trusted base?
3. What is the float `ensures` story for numeric code: does the default tactic carry a float spec, or does step 2 need one?
4. How should a GIL-holding call interact with the interpreter: release the GIL around the Rattle call, or hold it, and what does each cost at the boundary?
5. Should `rattle pyext` verify the `-z nodelete` link and the single-image rule at build time, or leave them to the packager?
6. Does the StableHLO path (step 4, with #24) need a different boundary type than DLPack for graph-level facts?

# Revisions

- 2026-12-19: initial draft. Corrects the #26 premise that Rattle cannot export (it can, per `ffi/README.md` and `rattle/tests/ffi/library`), reframes step 1 around preconditions checked at the boundary, and builds the shared-object section on the library rules already in the *ffi* README.
