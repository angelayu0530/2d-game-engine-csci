//! Shared by the benchmark binaries: `game-engine`, `pong`, `fight`, and `pokemon`.

use std::{
    fs::File,
    io::{self, BufWriter, Write},
    path::Path,
};

#[cfg(feature = "window")]
pub use preview::Preview;

pub fn warn_if_debug() {
    if cfg!(debug_assertions) {
        eprintln!("warning: debug build; timings are not representative, use --release");
    }
}

/// Creates the per-frame trace CSV at `path` with its header row, or `None`
/// when no trace was asked for.
pub fn trace_file(path: Option<&Path>, header: &str) -> io::Result<Option<BufWriter<File>>> {
    path.map(|path| {
        let mut out = BufWriter::new(File::create(path)?);
        writeln!(out, "{header}")?;
        Ok(out)
    })
    .transpose()
}

#[cfg(feature = "window")]
mod preview {
    use std::time::{Duration, Instant};

    use crate::{
        canvas::Canvas,
        window::{Error, Scale, Window, WindowConfig},
    };

    /// Redraw at most this often, so heavy loads are not slowed by drawing
    /// every step.
    const REDRAW: Duration = Duration::from_millis(16);

    /// A window showing a game while it is benchmarked (`--watch`). Closing
    /// it (or Esc) stops the drawing; the benchmark carries on headless.
    pub struct Preview {
        window: Option<Window>,
        canvas: Canvas,
        title: String,
        drawn: Option<Instant>,
    }

    impl Preview {
        pub fn open(title: String, width: usize, height: usize) -> Result<Self, Error> {
            let window = Window::open(&WindowConfig {
                title: title.clone(),
                width,
                height,
                scale: Scale::X2,
                fps: 0,
                ..WindowConfig::default()
            })?;
            Ok(Self {
                window: Some(window),
                canvas: Canvas::new(width, height),
                title,
                drawn: None,
            })
        }

        /// Shows step `step` of `steps` with `draw`, unless the last redraw
        /// was too recent. The final step is always shown.
        pub fn show(
            &mut self,
            trial: u32,
            step: usize,
            steps: usize,
            live: usize,
            draw: impl FnOnce(&mut Canvas),
        ) {
            let Some(window) = &mut self.window else {
                return;
            };
            if !window.is_open() {
                self.window = None;
                return;
            }
            if step < steps && self.drawn.is_some_and(|at| at.elapsed() < REDRAW) {
                return;
            }
            draw(&mut self.canvas);
            window.set_title(&format!(
                "{}  trial {}  step {step}/{steps}  {live} particles",
                self.title,
                trial + 1,
            ));
            if window.present(&self.canvas).is_err() {
                self.window = None;
            }
            self.drawn = Some(Instant::now());
        }
    }
}

#[cfg(test)]
mod tests {
    use std::io::Read;

    use super::trace_file;

    #[test]
    fn trace_file_starts_with_its_header() {
        assert!(trace_file(None, "a,b").unwrap().is_none());

        let path = std::env::temp_dir().join(format!("trace-file-{}.csv", std::process::id()));
        drop(trace_file(Some(&path), "a,b").unwrap());
        let mut written = String::new();
        std::fs::File::open(&path)
            .unwrap()
            .read_to_string(&mut written)
            .unwrap();
        std::fs::remove_file(&path).unwrap();
        assert_eq!(written, "a,b\n");
    }
}
