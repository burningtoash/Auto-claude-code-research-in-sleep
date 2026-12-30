# Benchmark B1: 2D Fixed Circular Cylinder at Re = 100

## Comparability Notes

1. **Characteristic length**: All reference values use cylinder diameter $D$, never radius $R$. WaterLily's example scripts frequently pass $R$ as `L`, which halves `Re` if not explicitly normalized.
2. **Blockage sensitivity**: Domain height $H/D < 20$ ($\beta > 5\%$) systematically elevates $\bar{C}_D$ and $St$. Comparisons against unconfined benchmarks require $H/D \ge 20$ (or matching literature blockage explicitly).
3. **Force decomposition**: WaterLily v1.13+ computes total aerodynamic force via momentum balance (`WaterLily.total_force`); viscous force is recovered as `total_force - pressure_force`. Using `pressure_force` alone omits viscous drag (~20–25% of total drag at $Re=100$).
4. **2D physical boundary**: Three-dimensional Mode A instability initiates at $Re_c \approx 188.5 \pm 1.0$ (Barkley & Henderson, 1996). Two-dimensional simulations above $Re \approx 188.5$ must be explicitly labeled as 2D-constrained idealized flows.
