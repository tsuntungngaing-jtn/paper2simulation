# RNG k–ε conversion

## COMSOL equation route

Use [COMSOL coefficient form PDEs](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_ref_equationbased.32.009.html)
with the reviewed case's `NativeRecipe.java` interface. This implements the steady
3D incompressible, constant-property, high-Re bulk closure without buoyancy,
additional sources, moving walls or compressibility. Establish applicability
independently. Do not apply this high-Re model down to a no-slip wall with
zero k and ε. Do not add a second built-in turbulent viscosity.

Use the [Foundation v12 source](https://cpp.openfoam.org/v12/RNGkEpsilon_8C_source.html)
and [diffusivity definitions](https://cpp.openfoam.org/v12/RNGkEpsilon_8H_source.html)
as a reproducible comparison revision. Check the paper's actual fork, settings,
limiters and boundary models separately. See [Yakhot et al.](https://doi.org/10.1063/1.858424)
for the closure background.

| Reference | Implementation in server/rng_closure.py |
| --- | --- |
| Constructor and effective diffusivities | νt = 0.0845 k²/ε, Dk = Dε = μ/ρ + νt/0.71942 |
| RNGkEpsilon.C 275–297 | S² = ∇U ∶ dev(∇U + ∇Uᵀ), G = νt S², η = √abs(S²) k/ε, R = η(1−η/4.38)/(1+0.012η³) |
| Transport at zero divergence | Sk = G−ε, Sε = [(1.42−R)G−1.68ε]ε/k |
| Momentum and heat | μeff = μ+ρνt, pstatic = p−2ρk/3 when solving for modified pressure, keff = kf+ρcpνt/Prt |

For φ = φ₀ exp(q) with a positive constant scale, substituting ∇φ = φ∇q
gives −div(D exp(q)∇q) = Sφ/φ₀ − exp(q) U·∇q. Divide both sides by
1 m²/s for the dimensionless dependent field. Zero initial q represents φ₀.
Log fields do not reproduce the original discrete bounding algorithm.

1. Prepare a trusted case template with `comp1/geom1`, named domain
   `rngFluid`, boundaries `rngInlet` and `rngWall`, and incompressible
   `spf/fp1` using u,v,w,p. Place `/*p2s:rng-build*/` in `build(Model m)`
   after creating these objects and before the stationary study. Place
   `/*p2s:rng-verify*/` in `verifyTree(Model m)`. Include both scalar
   PDEs in the solve. The ordinary worker and independent reader check the tree.
2. Supply SI `rngRho`, `rngMu` and positive `rngK0,rngKin,rngKw`
   (m²/s²) and `rngE0,rngEin,rngEw` (m²/s³). Derive inlet and matching
   surface data from the reviewed problem. Bind and check the matching
   surface traction, wall distance, y+, heat transfer and pressure convention
   in the template. The remaining scalar boundaries have zero diffusive flux.
   Resolve reverse inflow before using that outlet model.
3. For heat transfer add `--thermal`, fluid feature `ht/fluid1` and
   `rngKf,rngCp,rngPrt`. Bind its velocity, density and heat capacity
   consistently. Check conductivity on fluid only and keep the solid separate.
   Verify the intended material and wall settings, domain membership and
   actual active equations in [Equation View](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_ref_modeling.19.067.html).
4. Render before freezing inputs. Use the generated file as the COMSOL plan's recipe.

```text
python -m server.rng_closure TEMPLATE.java NativeRecipe.java --thermal
python -m unittest tests.test_rng_closure
```

## Rectangular channel with an equilibrium wall

The preceding fragment leaves the wall to the author. For a horizontal
rectangular passage with a symmetric top, side walls, base strip heater,
adiabatic downstream extension and optional vertical circular post, use
the self-contained experiment below. The template is a candidate for
native testing. Java compilation cannot establish the installed physics
feature names, correct load signs or a validated model.

```text
python -c "from server.rng_native import UNITS,signals; print(UNITS); print(signals())"
python -m server.rng_native parameters.json NativeRecipe.java --compile-only MULTIPHYSICS_ROOT
```

Omit the optional compiler argument for pure rendering. Compilation checks
the worker, probe and independent reader without loading a vendor model.
Supply all numeric SI parameters. Measure x from the inlet. Give body and
tail lengths, fluid span and height, one side thickness, base thickness,
strip start and end, post radius (zero for no post), axial center within
the body, selection tolerance and mesh bounds. The strip spans the full
solid width. Freeze the two material conductivities, fluid properties,
inlet speed, k and ε, positive log scales, modified outlet pressure,
inlet temperature, heat flux and reviewed wall coefficients. Check that
the paper supports the thermal areas and pressure convention.

The geometry represents the matching surfaces. Supply a uniform physical
offset `rngGap` for the collapsed layer, separately justified for every
wall. No offset is inferred from a tetrahedron size. For variable offsets,
unresolved viscous sublayers, moving walls or separated flow, use another
reviewed treatment. The code computes local u* = Cμw^¼√k and y+ = ρu*gap/μ.
For U+ = log(E y+)/κ, impose impermeability and a tangential
[weak load](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_general.47.22.html)
−ρu*Ut/U+, zero diffusive k flux and ε = u*³/(κ gap).
Compare [momentum](https://cpp.openfoam.org/v12/nutkWallFunctionFvPatchScalarField_8C_source.html)
and [dissipation](https://cpp.openfoam.org/v12/epsilonWallFunctionFvPatchScalarField_8C_source.html).
This continuous approximation does not reproduce a particular finite-volume
wall cell update. The independent scalar temperature rises represent K
divided by 1 K. Normalize diffusion by 1 W/(m K) and boundary loads by
1 W/m. Only fluid has advection. Use the
[Jayatilleke log branch](https://cpp.openfoam.org/v12/alphatJayatillekeWallFunctionFvPatchScalarField_8C_source.html)
with R = T+/(ρ cp u*) and apply (Ts−Tf)/R into fluid and its negative
into solid. Check the signs with a known heat balance.

## Host inspection without a solve

In a trusted Windows host context with existing authorization to use the
installation for inspection, pin a local JSON file. Include `action`
`INSPECT_UNSOLVED`, `host` (socket hostname), `operation_id`,
`authorization_ref` (existing scope only), `root` (absolute Multiphysics
directory), `version` (four file-version integers) and `parameters` as above.
Omit `timeout_s` to use the standalone host's existing worker timeout.
An explicit positive integer still limits the two workers together. Use the
installation's javac or its unique Eclipse batch compiler. An explicit
COMSOL_ROOT must match. Use a new output directory.

```text
python -m server.rng_inspect CONFIG SHA256 NEW_OUTPUT --stdio
```

The host exposes only `inspection_status()` and
`inspect_unsolved(config_sha256)`. Omitting `--stdio` performs the same
inspection immediately. This may consume a vendor license. Keep it separate
from a live managed service. The machine mutex, occupancy checks and
owned Windows Jobs apply. No caller Java, external model, queued action,
study launch or scientific pass is accepted. Compare `build.txt` and
`reopen.txt`, the unsolved model hash, active nodes, selections, coefficients,
report wiring and empty solver. Inspect logs for actual property names
on failure. Review default overrides and effective weak terms in Equation View.
An empty solution cannot establish expression evaluation or physical accuracy.

For a reviewed study, freeze the generated source and use the normal
managed profile and `workflow_run`. Query `workflow_status` with
`include_runtime=true` for the running process's package, PID, loaded
function digests and on-disk template digest. Compare using the same
interpreter, checkout path and `code_sha256_algorithm`. Unlabelled receipts used
the interpreter's default marshal format, which can vary with live references.
For offline diagnosis only, `runtime_identity(legacy=True)` reproduces that
encoding on the current objects. Keep historical receipts unchanged.
These digests alone cannot attest a Git commit
or a vendor session. Use `signals()` for native report definitions.
Under `numerical_verification.wall_model`, record `method` as
`rng-equilibrium`, reviewed `matching_surface`, `regime_basis`,
`inlet_basis` and `outlet_basis`. Assert `attached_high_re` only where
established. A post needs local `wake_evidence`. Preserve the original
independent review and veto. After independent readback, log-branch
violations, nonpositive streamwise wall traction and reverse flow leave
numerical support unresolved. Check local fields, separation, balances
and resolution even when these screens find no problem. Compare a wall
model only against a benchmark using the same formulation and coefficients.

Use `massInOutward` and `massOut` for a fixed fluid volume. For energy use
`energyInOutward`, `energyOut` and `jointOutward` with sensible enthalpy
relative to the inlet and axial diffusion. Compare the solid heat input
separately. An unobstructed duct can compare axial momentum fluxes
including modified pressure and normal viscous stress against `dragWall`.
For a circular post use `signals(params)` with the actual render parameters.
For the entire fluid volume bind the axial momentum balance to
`rngInlet: momentumInX`, `rngOutlet: momentumOutX`, `rngFlat: dragFlat`
and `rngPost: postReactionX`. Keep `postPressureX` and `postViscousX` as
separate measurements in N. Both readers sum them once. The wetted pin
excludes the root and cap. The remaining walls use the imposed tangential
load. Never add the overlapping whole-wall `dragWall` to this balance.

The pin integral uses the x component of (pI − μeff(∇u + ∇uᵀ))n
with the momentum equation's modified pressure and outward fluid normal.
At the [interior boundary](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_ref_definitions.21.042.html)
the mesh normal points from down to up. Use the difference of the
[one-sided traces](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_ref_definitions.21.036.html)
because only the fluid carries pressure and velocity. Confirm the active
side and partition on reopening. These are field
integrals, not discrete solver fluxes. Bind `speedSetting` separately from
`speedIn`. Select the paper's rectangular diameter or actual three-sided
wetted perimeter explicitly for Reynolds readback.

Each reader independently reduces the saved measurements. `dpBody` and
`dpTotal` use different static pressure planes. `bodyFanning` and
`bodyDarcy` use the rectangular diameter and measured inlet bulk speed.
`channelResistance` uses peak underside temperature and one strip's
power. `jointNuInlet` uses the strip power and area-mean solid interface
temperature relative to the inlet. Bind only matching definitions to
scores. Undefined ratios have no score. Changing the power scope,
pressure convention or length requires a distinct reviewed definition.

## Inlet and wall repair

Before a managed profile exists, run the following on the existing channel parameters
or inspection configuration and the existing physics review. Use a fresh output directory.

```sh
python -m server.rng_research original.json review.md draft --consult
python -m server.rng_native draft/parameters.json draft/NativeRecipe.java --compile-only MULTIPHYSICS_ROOT
```

The first command writes `proposal.json` and, when a change is available,
`parameters.json`. Omit `--consult` for arithmetic replay. In a prepared task
with `improvement.research_agent=true` and an active numerical veto,
`workflow_run` returns draft changes under `correction` and consults the researcher.
Review the
prediction, competing explanation and falsifier. A draft has no release
authority. Use the usual inspection on the changed recipe and the existing
independent review before submission. Keep the original for comparison.

- `epsilonInlet="upstream-flux"` retains prescribed k and interprets εin as
  the upstream feed. With inward velocity u at x=0, the transported flux is
  uε − D∂xε = uεin. The wall supplies the edge value. Check `epsFlux`
  against `epsFeed`, the inlet distribution and backflow on reopening.
  This is a conditional scalar transport application of the
  [Danckwerts inflow](https://doc.comsol.com/6.3/doc/com.comsol.help.porous/porous_ug_chemsptrans.08.68.html).
  Keep a documented pointwise inlet fixed if required by the source.
- `wallLaw="composite"` uses `wall_model.method="rng-composite"`. Match
  [momentum](https://cpp.openfoam.org/v12/nutkWallFunctionFvPatchScalarField_8C_source.html)
  and [heat](https://cpp.openfoam.org/v12/alphatJayatillekeWallFunctionFvPatchScalarField_8C_source.html)
  at their separate upper linear/log intersections. Low-branch shear is μUt/d,
  thermal resistance d/kf. Use the [OpenCFD exponential blend](https://api.openfoam.com/2212/epsilonWallFunctionFvPatchScalarField_8C_source.html)
  of 2νk/d² and u*³/(κd) for ε. The virtual distance d and bulk production
  stay fixed. This conditional matching-surface approximation does not reproduce
  finite-volume first-cell production, resolve transition or establish attachment.
  Check the upstream basis, matching distance, wall shear and local resolution.
  Compare the inlet and wall changes separately where each is admissible.
- A circular `postProbe` specifies `angles_rad` from the upstream pole,
  `heights_m` above the base, outward `offsets_m` and downstream `wake_m`
  from the rear pole. The draft derives exploratory spacing from mesh bounds.
  Check the actual [interpolated coordinates](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_results.52.075.html)
  after reopening. `minStress` then covers only flat walls, `minStressAll`
  retains the whole-wall projection. The poles are separate. Only overlapping
  sign changes in local tangential viscous traction and nearby velocity support
  candidate separation or reattachment. Use independently justified absolute
  uncertainty bands in `postProbe.errors` (`shear_pa`, `velocity_m_s`, `basis`).
  Without them retain samples and unresolved status. Examine axial flow and
  wall streamlines for three-dimensional effects. Wake recovery is separate.

## Independent verification

The offline tests compare the source against decaying homogeneous turbulence
(ε/k^1.68 constant), a shear field plus rigid rotation on both sides of
η = 4.38 and a spatially varying manufactured transport operator. Test
roundoff and integration tolerances apply only to these arithmetic checks.

Independence concerns the reference data and physical conditions. Use an
existing authorized comparison where possible. For a distinct benchmark
use `rng_benchmark: true`, the same generated closure and thermal mode, and
independent `numerical_verification.accuracy` references for its outputs.
Use the existing managed runner, save and independently reopen. Compare
velocity, reattachment and near-wall observables for a matched separated
flow such as the [backward-facing step](https://doc.comsol.com/6.3/doc/com.comsol.help.models.cfd.turbulent_backstep/turbulent_backstep.html).
Use independent experimental data with matched inlet, wall and geometry.
For heat transfer add an independently matched thermal reference. Freeze
reference uncertainty and justified error budgets before scoring. Check wall
treatment, inlet turbulence, pressure, refinement and solver error separately.
A stock model's output or a passing paper score cannot validate this implementation.

For a production conversion provide a task-level `rng_routes` mapping in
the existing frozen scientific task. Record findings under `comsol-equations`,
`openfoam`, `fluent`, `sst`. Each finding cites `source`. Record
`unavailable: true` only for a demonstrated incompatibility or scope limit.
For an applicable route record `scope`, `version`, `adapter` as true based
on the current assignment, actual host version and verified runner. These
are review findings and confer no permissions. Investigate missing evidence
without asking again for an unchanged grant. A conditional study can start
without an independent benchmark when the physics review permits it.
Omit `benchmark` when none is part of the study. Preserve any frozen
validation commitments. Independent evidence can take these forms.

- **Same case** uses `{"mode":"held-out"}`. Freeze independent, matched,
  unscored observations in `numerical_verification.held_out` keyed by actual
  native signal names. Use the existing reference accuracy schema, including
  `definition`, `unit`, `window`, `value`, `reference_source`, `matching_conditions`,
  `independence`, method, applicability and justified budget targeting
  `held_out/SIGNAL`. Use `field` equal to `flow` and, for thermal coupling,
  include a separate `thermal` observation. Check that the source is independent
  of calibration and scoring and that it tests the closure under review.
  A prescribed inlet, algebraic consistency check or another geometry's data
  cannot validate a wake. The references are known before submission. The
  computed values come only from the independently reopened solution.
  Absent measurements, unsupported tolerances and conflicts affect numerical
  verification, corrective eligibility and archive replay. They do not change
  the paper score or create a second submission.
- **Earlier selected case** uses `{"selected_case":"BENCHMARK_DIRECTORY"}`
  for a benchmark already covered by the same frozen ordered selection.
  The managed queue resolves its task hash and completed journal evidence,
  then replays the actual terminal and independent readback. Never add a
  case to a frozen selection, relabel the paper as a benchmark, copy its
  solution, or create a new budget for an existing operation.
- **Previously archived benchmark** keeps the absolute benchmark `task`,
  `task_sha256`, last `terminal_sha256` and archived `verification` object.

Report the unverified closure separately from the conditional paper score.
Check supported native RNG routes in parallel. Missing evidence alone
cannot establish native availability or SST eligibility.

## Stationary recovery

Keep the published recipe and the failed terminal. An unsuccessful solve has no paper score.
In the [6.3 stationary solver](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_ref_solver.36.118.html),
automatically damped Newton checks convergence at full damping. For a tolerance-controlled
[segregated step](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_solver.51.42.html)
using `auto`, compare the smaller of the solution estimate and the residual estimate times
the active residual factor with the effective tolerance. Read the controlling study or solver,
the tolerance factor and the actual log. A manual scale of one denotes a natural-log unit.
An inner step ending does not prove outer convergence.

For an independently reviewed new numerical trial, start from the exact physical parameters.
The following changes are separable. A failed trial returns to diagnosis on the original
clock. Keep the last verified settings for comparison and never relaunch a failed asset.

* `stationary="backtracking"` with `flow_seed="inlet"` tests weak initial advection before
  the first flow update. Only the [velocity guess](https://doc.comsol.com/6.3/doc/com.comsol.help.cfd/cfd_ug_fluidflow_single.06.029.html)
  changes. For a straight channel use the prescribed inlet. For a through-post use
  ψ = U Y F(t), with centered X,Y, t = X²+Y², a the post radius and b the inscribed
  support radius. On a² ≤ t < b² use F = 1 − (a²/t)((b²−t)/(b²−a²))³ and outside use F = 1.
  The curl (ψ_y,−ψ_x,0) is solenoidal, tangent to the post and preserves section flow.
  Check the initialization source and interpolated field before attributing a response.
* `log_transport="specific"` changes numerical weighting. With a = a₀ exp(q), divide the
  continuous transport equation by a. The right hand side in coefficient form is
  S/a + D|∇q|² − u·∇q with diffusion D. The inlet condition becomes
  D∂ₙZ = u(εin/ε − 1). The production and destruction rates follow the incompressible
  [Foundation v12 equations](https://cpp.openfoam.org/v12/RNGkEpsilon_8C_source.html).
  Use only in the positive domain. Recheck the original physical fluxes, finite positive
  reconstructed fields and independent balances because finite-element weighting changes.
* For repeated pre-row nonfinite residuals after one measured constant flow step,
  `flow_search` specifies that measured upper bound. Use native full-estimate backtracking
  with a fresh Jacobian and one flow update per sweep. Check the actual damping column.
  If the first update is unchanged the smaller-step hypothesis remains untested.
  The older `first_flow` expression is retained for historical verification. The API
  documents a real `subdamp` and gives no guarantee of dynamic reevaluation.

After any change, a finite next joint row tests only the immediate failure. Repeating
the failure with the change effective refutes its sufficiency. Inspect `rng-extrema.txt`
for integration-point extrema in the fluid, inlet and walls. These outer samples do not
identify rejected trials, exact failure locations or the first nonfinite expression.
Missing samples remain unknown. Preserve all vetoes and require the usual independent
review of the exact changed expressions before a managed revision.

## Matching surfaces and power scope

Use `python -m server.scientific_readback INPUT_JSON` to calculate diagnostics.
Bind the matching signals in the reviewed numerical conditions to test actual
reopened fields. Use `role=realization`, the independently measured `observed`
signal, its unit and the usual condition budget. These diagnostics cannot
substitute for an independent reference.

- `kind=equilibrium_wall` uses local positive SI `distance,k,rho,mu,speed,cmu,kappa,E`
  and a signed streamwise shear `signed_shear`. Record `wall_basis`,
  `attachment_basis` and whether `attached` applies. Distance is the actual
  wall-to-matching-surface distance. Use local k and the wall model's own
  constants. Inlet seeds are inappropriate substitutes. With u* = Cμ^¼ √k,
  y+ = ρ u* y/μ and U+ = ln(E y+)/κ, compare the traction magnitude
  `shear` (Pa) to ρ u* |Ut|/U+ and `epsilon` (m²/s³) to u*³/(κy).
  See [OpenFOAM wall viscosity](https://cpp.openfoam.org/v12/nutkWallFunctionFvPatchScalarField_8C_source.html)
  and [dissipation](https://cpp.openfoam.org/v12/epsilonWallFunctionFvPatchScalarField_8C_source.html).
  For `quantity=thermal_resistance` (m² K/W) add `cp,conductivity,prt` and
  compare the temperature jump per unit heat flux to T+/(ρ cp u*) using
  [Jayatilleke](https://cpp.openfoam.org/v12/alphatJayatillekeWallFunctionFvPatchScalarField_8C_source.html).
  The log branch requires y+ above the upper intersection with the relevant
  linear law. Outside that branch, at reversal or in non-equilibrium flow,
  retain the gap and resolve the near-wall model independently. Checking
  values does not impose traction or heat coupling on a native boundary.
- `kind=resistance` uses `peak,inlet,power` report keys (K, K, W),
  `power_basis` and `quantity=unit_k_w` or `system_k_w` (K/W). Include a
  sourced `equivalent_units` count only for identical, equally powered
  repeated domains. Report both values when justified. Preserve the original
  denominator and never select it by proximity to a target.

## Native alternatives and conditional conclusion

Check authorized native options using current host and adapter evidence.
OpenFOAM needs its own already authorized runner. This Windows service
cannot dispatch OpenFOAM. For a fresh prepared Fluent case set plan
`viscous` to `rng-ke` only after confirming the installed settings API.
The worker checks k-epsilon and rng at load and reopen. Verify the
[Fluent formulation](https://ansyshelp.ansys.com/public/views/secured/corp/v251/en/flu_th/flu_th_sec_turb_rng.html),
wall treatment and coefficient choices separately. The structured geometry
builder has no new turbulence preset.

Use `viscous: sst` only when the earlier routes are inapplicable and the
existing scope covers the substitution. In a COMSOL SST recipe check
the actual interface, settings and wall treatment in verifyTree. A plan label
alone cannot verify those settings. Hold geometry, boundary data and
observables fixed for model comparisons. Resolve numerical uncertainty
within each model first. Preserve unverified differences separately.
Passing conversions archive as CONDITIONAL_PASS. Any result lacking valid
native evidence remains subject to the existing scientific checks.
