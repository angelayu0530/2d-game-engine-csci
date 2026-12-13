"""Run with a Python environment containing matplotlib."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('plot', Path(__file__).parents[1] / 'scripts/plot.py')
plot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plot)


def row(time, live=10, trial='0'):
    return dict(mode='pokemon-auto', allocator='heap', frame='0', trial=trial,
                step_ns=str(time), live=str(live), reserved_bytes='200', wins='0', catches='0')


class TraceTests(unittest.TestCase):
    def test_files_are_trials_not_lines(self):
        series = plot.trace_series([Path('a.csv'), Path('b.csv')], [[row(1000)], [row(3000)]])
        self.assertEqual(len(series), 1)
        self.assertEqual(series[0]['allocator'], 'heap')
        self.assertEqual(series[0]['trials'], 2)
        self.assertEqual(series[0]['step_us'], [2.0])

    def test_multiple_trials_in_one_file(self):
        series = plot.trace_series([Path('a.csv')], [[row(1000), row(3000, trial='1')]])
        self.assertEqual(series[0]['step_us'], [2.0])
        self.assertEqual(series[0]['trials'], 2)

    def test_different_particle_loads_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'different workloads'):
            plot.trace_series([Path('a.csv'), Path('b.csv')], [[row(1000)], [row(3000, live=20)]])


def summary_row(allocator, count, sim, rss, burst=None):
    return {
        'allocator': allocator,
        'peak_live': str(count),
        'burst': str(count if burst is None else burst),
        'sim_ns': str(sim),
        'peak_rss_bytes': str(rss),
    }


class SummaryTests(unittest.TestCase):
    def test_object_count_axis_when_peak_live_matches_burst(self):
        rows = [summary_row('heap', 10000, 1, 1), summary_row('heap', 1000000, 2, 2)]
        self.assertEqual(plot.scale_axis(rows), ('peak_live', 'object count'))

    def test_peak_live_axis_when_burst_is_not_the_population(self):
        rows = [
            summary_row('heap', 1000, 1, 1, burst=32),
            summary_row('heap', 5000, 1, 1, burst=256),
        ]
        self.assertEqual(plot.scale_axis(rows), ('peak_live', 'peak live particles'))

    def test_single_load_has_no_scale_axis(self):
        self.assertEqual(plot.scale_axis([summary_row('heap', 10, 1, 1)]), (None, None))

    def test_pokemon_summary_normalizes_without_mutating_input(self):
        rows = [dict(summary_row('heap', 1000, 1000000, 100000), frames='100')]
        normalized = plot.per_frame_rows(rows)
        self.assertEqual(float(normalized[0]['fps']), 100000)
        self.assertEqual(float(normalized[0]['rss_per_particle']), 100)
        self.assertNotIn('fps', rows[0])

    def test_zero_duration_is_rejected(self):
        rows = [dict(summary_row('heap', n, 0, 100), frames='1') for n in (10, 100)]
        with self.assertRaisesRegex(ValueError, 'positive'):
            list(plot.game_summary_charts(rows))

    def test_summary_writes_one_image_per_chart(self):
        rows = []
        for allocator, sim in (('heap', 500), ('pool', 100), ('arena', 200)):
            for count in (10000, 1000000):
                rows.append(dict(summary_row(allocator, count, sim * count, count * 30),
                                 frames='60', reserved_bytes=str(count * 20), mode='pokemon-auto'))
        out = Path(tempfile.mkdtemp())
        names = [plot.save(fig, out, name).name for name, fig in plot.game_summary_charts(rows)]
        self.assertEqual(names, ['fps.png', 'memory.png'])
        for name in names:
            self.assertGreater((out / name).stat().st_size, 1000)


def trace_row(allocator, frame, step):
    return dict(mode='cpu-vs-cpu', allocator=allocator, trial='0', frame=str(frame), step_ns=str(step),
                live='5', reserved_bytes='100', score_left='0', score_right='0', created='1', retired='1',
                minor_faults='0', rss_bytes='1000000', draw_ns='10')


class FrameMetricTests(unittest.TestCase):
    def test_one_chart_per_metric(self):
        tables = [[trace_row(a, f, 1000 * (i + 1)) for f in range(20)] for i, a in enumerate(plot.ALLOCATORS)]
        traces = plot.trace_series([Path(f'{a}.csv') for a in plot.ALLOCATORS], tables)
        charts = list(plot.frame_metric_charts(traces))
        self.assertEqual([name for name, _ in charts], ['fps-pong', 'low-fps-pong', 'reserved-pong', 'rss-pong'])
        for _, fig in charts:
            self.assertEqual(len(fig.axes), 1)
            plot.plt.close(fig)


if __name__ == '__main__':
    unittest.main()
