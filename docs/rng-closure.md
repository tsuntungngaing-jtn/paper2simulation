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
without asking again for an unchanged grant. Choose the COMSOL finding's
`benchmark` from the evidence already within scope.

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

If the custom benchmark is missing, pursue a supported native RNG route.
Do not assume a native runner exists or declare SST eligible merely because
the custom evidence is missing. Continue design and source checks.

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
