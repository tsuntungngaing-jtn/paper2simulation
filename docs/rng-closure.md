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

For native verification use a separate authorized benchmark task with
`rng_benchmark: true`, the same generated closure and thermal mode, and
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
without asking again for an unchanged grant. The COMSOL finding's `benchmark`
contains the absolute benchmark `task`, `task_sha256`, last `terminal_sha256`
and the archived `verification` object. The workflow rechecks the terminal,
independent reader and verification against the ledger before production
release. Model preparation and benchmark execution need no prior benchmark result.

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
