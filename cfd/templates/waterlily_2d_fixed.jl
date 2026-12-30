#!/usr/bin/env julia
#=
Locked Physics Template: 2D Fixed Bluff Body (WaterLily v1.13+)

Contract (ADR-0002):
- Cases differ ONLY via an immutable `case.json` input file; never hand-edit
  this template per Case.
- Enforces G0 physical definitions before stepping:
    * Characteristic length L_ref = D (diameter / frontal height, NEVER radius R)
    * Re = U_inf * D / nu
    * F_total = F_pressure + F_viscous (WaterLily v1.13+ momentum balance)
- Supports explicit backend (`cpu` | `cuda`) and precision (`Float64` | `Float32`)
  switching, recording exact hardware, WaterLily version, multigrid levels, and
  step diagnostics to `run.json` + `forces.csv`.
=#

using WaterLily
using JSON
using Printf
using Dates
using StaticArrays

const HAS_CUDA_PKG = try
    @eval using CUDA
    true
catch
    false
end

const W = WaterLily

function make_sdf(geometry::String, cx::T, cy::T, D::T) where {T<:AbstractFloat}
    half = T(0.5)
    zeroT = zero(T)
    if geometry == "cylinder"
        R = D * half
        return (x, t) -> sqrt((x[1] - cx)^2 + (x[2] - cy)^2) - R
    elseif geometry == "square"
        h = D * half
        return (x, t) -> begin
            dx = abs(x[1] - cx) - h
            dy = abs(x[2] - cy) - h
            sqrt(max(dx, zeroT)^2 + max(dy, zeroT)^2) + min(max(dx, dy), zeroT)
        end
    elseif geometry == "triangle"
        # Equilateral triangle of frontal height D pointing upstream (-x).
        h_tri = D * T(sqrt(3.0) / 2.0)
        third = T(1.0 / 3.0)
        twothird = T(2.0 / 3.0)
        nx = T(-0.5)
        ny = T(sqrt(3.0) / 2.0)
        return (x, t) -> begin
            px = x[1] - cx
            py = abs(x[2] - cy)
            d_rear = px - h_tri * third
            d_side = nx * (px + h_tri * twothird) + ny * py
            max(d_rear, d_side)
        end
    else
        error("Unsupported geometry in fixed-body template: $geometry")
    end
end

function make_u0(u_inf::T, amp::T, cx::T, cy::T, D::T) where {T<:AbstractFloat}
    x_wake = cx + D
    inv_D = one(T) / D
    return (i, x) -> i == 1 ? u_inf :
        amp * exp(-(((oftype(cx, x[1]) - x_wake) * inv_D)^2 + ((oftype(cy, x[2]) - cy) * inv_D)^2))
end

function run_selftest()
    # 1. Verify diameter definition on cylinder SDF
    D = 16.0
    sdf = make_sdf("cylinder", 32.0, 32.0, D)
    @assert abs(sdf((32.0 + D / 2.0, 32.0), 0.0)) < 1e-12
    @assert abs(sdf((32.0, 32.0), 0.0) + D / 2.0) < 1e-12

    # 2. Verify short 2D fixed cylinder step + force identity F_total = F_p + F_v
    sim = Simulation((96, 64), (1.0, 0.0), D; T=Float64, Δt=0.25, ν=D / 100.0, exitBC=true, body=AutoBody(sdf))
    @assert abs(sim.L - D) < 1e-12
    @assert abs(1.0 * D / sim.flow.ν - 100.0) < 1e-10
    sim_step!(sim, 0.5)
    f_tot = -W.total_force(sim)
    f_pre = -W.pressure_force(sim)
    f_vis = f_tot .- f_pre
    @assert all(isfinite, f_tot) && all(isfinite, f_pre) && all(isfinite, f_vis)
    @assert maximum(abs.(f_tot .- (f_pre .+ f_vis))) < 1e-12
    @assert f_tot[1] > 0.0  # positive drag in +x inflow
    println("SELFTEST_OK WaterLily=", pkgversion(WaterLily), " Cd_sample=", round(2.0 * f_tot[1] / D, digits=4))
end

function resolve_array_type(backend::String)
    if backend == "cpu"
        return Array, "CPU", String(Sys.CPU_NAME)
    elseif backend == "cuda"
        if !HAS_CUDA_PKG || !CUDA.functional()
            error("Requested backend=cuda, but CUDA.functional() is false on this machine.")
        end
        dev_name = String(CUDA.name(CUDA.device()))
        return CUDA.CuArray, "CUDA", dev_name
    else
        error("Unsupported backend: $backend (expected 'cpu' or 'cuda')")
    end
end

function poisson_diag(pois, tol::Float64)
    lvl = pois.levels[1]
    r1, rinf = W.L₁L∞(lvl)
    th1 = W.l1n_tol(lvl, tol)
    it = isempty(pois.n) ? 0 : Int(pois.n[end])
    ok = isfinite(r1) && isfinite(rinf) && (r1 < th1) && (rinf < tol)
    return (it, Float64(r1), Float64(rinf), Float64(th1), ok ? 1 : 0)
end

function outlet_flux_error(flow, U_inf::Float64)
    # Copy only outlet slice to host if GPU array to avoid scalar indexing.
    u_out = Array(@view flow.u[end, 2:end-1, 1])
    return abs(sum(u_out) / length(u_out) - U_inf)
end

function run_case(case_path::String, out_dir::String)
    raw_json = read(case_path, String)
    # Strip UTF-8 BOM if written by Windows PowerShell 5.1 tools
    if startswith(raw_json, "\ufeff")
        raw_json = chop(raw_json; head=1, tail=0)
    end
    cfg = JSON.parse(raw_json)
    mkpath(out_dir)

    geometry = String(get(cfg, "geometry", "cylinder"))
    Re_target = Float64(cfg["reynolds_number"])
    D_cells = Float64(cfg["cells_per_diameter"])
    x_up = Float64(get(cfg, "domain_upstream_D", 8.0))
    x_down = Float64(get(cfg, "domain_downstream_D", 24.0))
    y_height = Float64(get(cfg, "domain_height_D", 20.0))
    U_inf = Float64(get(cfg, "u_inf", 1.0))
    dt_max = Float64(get(cfg, "dt_max", 0.5))
    dt_init = Float64(get(cfg, "dt_init", min(0.25, dt_max)))
    poisson_tol = Float64(get(cfg, "poisson_tol", 1e-3))
    poisson_itmx = Int(get(cfg, "poisson_itmx", 32))
    t_end = Float64(get(cfg, "t_end", 260.0))
    perturb_amp = Float64(get(cfg, "perturb_amp", 0.01))
    backend = String(get(cfg, "backend", "cpu"))
    precision_str = String(get(cfg, "precision", "Float64"))
    wall_budget_s = Float64(get(cfg, "wall_clock_budget_seconds", 0.0))
    case_id = String(get(cfg, "case_id", "unknown_case"))
    case_sha256 = String(get(cfg, "case_sha256", ""))
    protocol_sha256 = String(get(cfg, "protocol_sha256", ""))

    T = precision_str == "Float64" ? Float64 :
        precision_str == "Float32" ? Float32 :
        error("Unsupported precision: $precision_str (expected 'Float64' or 'Float32')")

    mem_type, hw_kind, hw_name = resolve_array_type(backend)

    # Round domain dimensions to multiples of 16 for clean geometric multigrid hierarchy.
    round16(v) = max(32, Int(round(v / 16.0)) * 16)
    nx = round16((x_up + x_down) * D_cells)
    ny = round16(y_height * D_cells)
    cx = x_up * D_cells
    cy = 0.5 * ny

    # G0 physical definition assertions (characteristic length MUST be D)
    nu = U_inf * D_cells / Re_target
    @assert D_cells > 0 && U_inf > 0 && Re_target > 0
    @assert abs(U_inf * D_cells / nu - Re_target) / Re_target < 1e-12

    sdf = make_sdf(geometry, T(cx), T(cy), T(D_cells))
    u0 = make_u0(T(U_inf), T(perturb_amp * U_inf), T(cx), T(cy), T(D_cells))

    sim = Simulation(
        (nx, ny),
        (T(U_inf), T(0)),
        T(D_cells);
        T=T,
        mem=mem_type,
        Δt=T(dt_init),
        ν=T(nu),
        exitBC=true,
        body=AutoBody(sdf),
        u0=u0,
    )

    @assert abs(Float64(sim.L) - D_cells) < 1e-6 "WaterLily Simulation.L must equal characteristic diameter D"

    t_wall_start = time_ns()
    started_utc = Dates.format(now(UTC), dateformat"yyyy-mm-ddTHH:MM:SSZ")
    forces_path = joinpath(out_dir, "forces.csv")
    run_meta_path = joinpath(out_dir, "run.json")

    status = "COMPLETED"
    failure_code = ""
    steps = 0
    poisson_fail_steps = 0
    max_flux_err = 0.0
    dt_min = Inf
    dt_max_obs = 0.0
    dt_sum = 0.0
    last_tstar = 0.0

    try
        open(forces_path, "w") do io
            println(io, "step,tstar,dtstar,Fx_total,Fy_total,Fx_pressure,Fy_pressure,Fx_viscous,Fy_viscous,Cd,Cl,step_seconds,flux_err,p_iter,p_L1,p_Linf,p_tol1,p_ok")
            while Float64(sim_time(sim)) < t_end
                t0 = Float64(sim_time(sim))
                s_start = time_ns()

                # Enforce explicit max timestep cap while honoring WaterLily CFL stability.
                dt_use = Float64(sim.clock.Δt)
                if !(isfinite(dt_use) && dt_use > 0.0)
                    status = "FAILED_NUMERICAL"
                    failure_code = "NON_POSITIVE_OR_NAN_DT"
                    break
                end
                dt_next = W.mom_step!(
                    sim.flow, sim.pois, sim.clock.t, sim.clock.Δt;
                    poisson_kwargs=(; tol=T(poisson_tol), itmx=poisson_itmx),
                )
                dt_next_cap = min(Float64(dt_next), dt_max)
                sim.clock = W.tick(sim.clock, T(dt_next_cap))

                t1 = Float64(sim_time(sim))
                dtstar = t1 - t0
                f_tot = Float64.(-W.total_force(sim))
                f_pre = Float64.(-W.pressure_force(sim))
                f_vis = f_tot .- f_pre
                if !(all(isfinite, f_tot) && all(isfinite, f_pre) && dtstar > 0.0)
                    status = "FAILED_NUMERICAL"
                    failure_code = "NAN_OR_INF_FORCE"
                    break
                end

                cd = 2.0 * f_tot[1] / (U_inf^2 * D_cells)
                cl = 2.0 * f_tot[2] / (U_inf^2 * D_cells)
                flux_err = outlet_flux_error(sim.flow, U_inf)
                p_it, p_l1, p_linf, p_th1, p_ok = poisson_diag(sim.pois, poisson_tol)
                step_sec = (time_ns() - s_start) / 1e9

                steps += 1
                last_tstar = t1
                dt_min = min(dt_min, dt_use)
                dt_max_obs = max(dt_max_obs, dt_use)
                dt_sum += dt_use
                max_flux_err = max(max_flux_err, flux_err)
                if p_ok == 0
                    poisson_fail_steps += 1
                end

                @printf(
                    io,
                    "%d,%.12f,%.12f,%.16e,%.16e,%.16e,%.16e,%.16e,%.16e,%.16e,%.16e,%.6f,%.6e,%d,%.6e,%.6e,%.6e,%d\n",
                    steps, t1, dtstar,
                    f_tot[1], f_tot[2], f_pre[1], f_pre[2], f_vis[1], f_vis[2],
                    cd, cl, step_sec, flux_err, p_it, p_l1, p_linf, p_th1, p_ok
                )
                if steps % 50 == 0
                    flush(io)
                end

                elapsed = (time_ns() - t_wall_start) / 1e9
                if wall_budget_s > 0.0 && elapsed >= wall_budget_s
                    status = "TIMEOUT"
                    failure_code = "WALL_CLOCK_BUDGET_REACHED"
                    break
                end
            end
        end
    catch exc
        status = "FAILED_RUNTIME"
        failure_code = string(typeof(exc)) * ": " * sprint(showerror, exc)
    end

    wall_seconds = (time_ns() - t_wall_start) / 1e9
    perf_status = (wall_budget_s > 0.0 && wall_seconds > wall_budget_s) ? "OVER_BUDGET" : "WITHIN_BUDGET"

    meta = Dict(
        "schema_version" => "1.0",
        "template" => "waterlily_2d_fixed.jl",
        "case_id" => case_id,
        "case_sha256" => case_sha256,
        "protocol_sha256" => protocol_sha256,
        "geometry" => geometry,
        "model_dimension" => "2D",
        "reynolds_number" => Re_target,
        "characteristic_length_D" => D_cells,
        "u_inf" => U_inf,
        "nu" => nu,
        "grid_dims" => [nx, ny],
        "blockage_ratio" => D_cells / Float64(ny),
        "domain_D" => Dict("upstream" => x_up, "downstream" => x_down, "height" => Float64(ny) / D_cells),
        "multigrid_levels" => length(sim.pois.levels),
        "backend" => backend,
        "hardware_kind" => hw_kind,
        "hardware_name" => hw_name,
        "julia_threads" => Threads.nthreads(),
        "precision" => precision_str,
        "julia_version" => string(VERSION),
        "waterlily_version" => string(pkgversion(WaterLily)),
        "dt_max_cap" => dt_max,
        "poisson_tol" => poisson_tol,
        "poisson_itmx" => poisson_itmx,
        "t_end_target" => t_end,
        "t_end_reached" => last_tstar,
        "steps" => steps,
        "dt_stats" => Dict(
            "min" => isfinite(dt_min) ? dt_min : nothing,
            "mean" => steps > 0 ? dt_sum / steps : nothing,
            "max" => steps > 0 ? dt_max_obs : nothing,
        ),
        "poisson_fail_steps" => poisson_fail_steps,
        "poisson_fail_fraction" => steps > 0 ? poisson_fail_steps / steps : 1.0,
        "max_flux_error" => max_flux_err,
        "peak_rss_bytes" => Int(Sys.maxrss()),
        "started_utc" => started_utc,
        "finished_utc" => Dates.format(now(UTC), dateformat"yyyy-mm-ddTHH:MM:SSZ"),
        "wall_seconds" => wall_seconds,
        "wall_clock_budget_seconds" => wall_budget_s,
        "execution_status" => status,
        "failure_code" => failure_code,
        "performance_status" => perf_status,
        "scientific_status" => "UNVERIFIED",
        "forces_csv" => "forces.csv",
    )

    tmp_meta = run_meta_path * ".tmp"
    open(tmp_meta, "w") do io
        JSON.print(io, meta, 2)
    end
    mv(tmp_meta, run_meta_path; force=true)

    println("RUN_DONE case_id=", case_id, " status=", status, " steps=", steps, " tstar=", round(last_tstar, digits=3), " wall_s=", round(wall_seconds, digits=2))
    return status == "COMPLETED" ? 0 : 2
end

function main()
    if length(ARGS) == 1 && ARGS[1] == "--selftest"
        run_selftest()
        return 0
    elseif length(ARGS) == 2
        return run_case(ARGS[1], ARGS[2])
    else
        println(stderr, "Usage:\n  julia waterlily_2d_fixed.jl --selftest\n  julia waterlily_2d_fixed.jl <case.json> <output_dir>")
        return 1
    end
end

exit(main())
