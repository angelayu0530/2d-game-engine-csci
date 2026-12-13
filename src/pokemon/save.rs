use super::{Allocator, Config, MAP, Monster, Pokemon, Species, State};
use crate::particle::ParticleType;
use std::{
    fs::{self, OpenOptions},
    io::{self, Write},
    path::Path,
};

fn invalid() -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        "Invalid or unsupported Pokemon save",
    )
}
struct Words<'a>(std::str::SplitWhitespace<'a>);
impl Words<'_> {
    fn number<T: std::str::FromStr>(&mut self) -> io::Result<T> {
        self.0
            .next()
            .ok_or_else(invalid)?
            .parse()
            .map_err(|_| invalid())
    }
    fn monster(&mut self, legacy: bool) -> io::Result<Monster> {
        let species = if legacy {
            match self.number::<u8>()? {
                0 => Species::Charmander,
                1 => Species::Bulbasaur,
                2 => Species::Squirtle,
                _ => return Err(invalid()),
            }
        } else {
            Species::from_u8(self.number()?).ok_or_else(invalid)?
        };
        let m = Monster {
            species,
            level: self.number()?,
            hp: self.number()?,
            xp: self.number()?,
        };
        if !(1..=100).contains(&m.level) || m.hp > m.max_hp() {
            return Err(invalid());
        }
        Ok(m)
    }
}
impl<A: Allocator> Pokemon<A> {
    pub fn snapshot(&self) -> String {
        fn monster(text: &mut String, m: Monster) {
            text.push_str(&format!(
                "{} {} {} {}\n",
                m.species as u8, m.level, m.hp, m.xp
            ));
        }
        let mut text = format!(
            "POKEMON_SAVE_3\n{} {} {} {} {}\n{} {} {} {} {} {} {}\n",
            self.cfg.seed,
            self.cfg.burst,
            self.cfg.lifetime,
            self.cfg.trail,
            self.cfg.dt,
            self.rng,
            self.frame,
            self.created,
            self.retired,
            self.updates,
            self.peak_live,
            self.peak_reserved
        );
        let s = &self.state;
        text.push_str(&format!(
            "{} {} {} {} {} {} {}\n",
            s.position[0], s.position[1], s.balls, s.encounters, s.wins, s.losses, s.catches
        ));
        monster(&mut text, s.starter);
        text.push_str(&format!("{}\n", u8::from(s.wild.is_some())));
        if let Some(m) = s.wild {
            monster(&mut text, m);
        }
        text.push_str(&format!("{}\n", s.collection.len()));
        for &m in &s.collection {
            monster(&mut text, m);
        }
        text.push_str(&format!("{}\n", u8::from(s.pending.is_some())));
        if let Some(m) = s.pending {
            monster(&mut text, m);
        }
        // Effects are saved as a standard particle: position, velocity, lifetime.
        text.push_str(&format!("{}\n", self.handles.len()));
        for &handle in &self.handles {
            let p = self.alloc.get(handle);
            let ([x, y], [vx, vy]) = (p.pos(), p.vel());
            text.push_str(&format!(
                "{} {} {} {} {}\n",
                x.to_bits(),
                y.to_bits(),
                vx.to_bits(),
                vy.to_bits(),
                p.lifetime()
            ));
        }
        text
    }

    pub fn save(&self, path: &Path) -> io::Result<()> {
        let text = self.snapshot();
        let mut temporary = path.as_os_str().to_os_string();
        temporary.push(format!(".{}.tmp", std::process::id()));
        let temporary = std::path::PathBuf::from(temporary);
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temporary)?;
        let result = (|| {
            file.write_all(text.as_bytes())?;
            file.sync_all()?;
            fs::rename(&temporary, path)
        })();
        if result.is_err() {
            let _ = fs::remove_file(&temporary);
        }
        result
    }
    pub fn load(path: &Path) -> io::Result<Self> {
        Self::from_snapshot(&fs::read_to_string(path)?)
    }
    /// Loads `path`, or `None` when it does not exist yet.
    pub fn resume(path: &Path) -> io::Result<Option<Self>> {
        match Self::load(path) {
            Ok(game) => Ok(Some(game)),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(error),
        }
    }

    pub fn from_snapshot(text: &str) -> io::Result<Self> {
        let mut words = Words(text.split_whitespace());
        let version = words.0.next();
        let (legacy, has_timing) = match version {
            Some("POKEMON_SAVE_1") => (true, false),
            Some("POKEMON_SAVE_2") => (true, true),
            Some("POKEMON_SAVE_3") => (false, true),
            _ => return Err(invalid()),
        };
        let cfg = Config {
            seed: words.number()?,
            burst: words.number()?,
            lifetime: words.number()?,
            trail: if has_timing { words.number()? } else { 0 },
            dt: if has_timing {
                words.number()?
            } else {
                1.0 / 60.0
            },
        };
        if cfg.lifetime == 0 || !cfg.dt.is_finite() || cfg.dt <= 0.0 {
            return Err(invalid());
        }
        let mut game = Self::new(cfg);
        game.rng = words.number()?;
        game.frame = words.number()?;
        game.created = words.number()?;
        game.retired = words.number()?;
        game.updates = words.number()?;
        game.peak_live = words.number()?;
        game.peak_reserved = words.number()?;
        let position: [usize; 2] = [words.number()?, words.number()?];
        let balls = words.number()?;
        let encounters = words.number()?;
        let wins = words.number()?;
        let losses = words.number()?;
        let catches = words.number()?;
        let starter = words.monster(legacy)?;
        let wild = match words.number::<u8>()? {
            0 => None,
            1 => Some(words.monster(legacy)?),
            _ => return Err(invalid()),
        };
        let count = words.number::<usize>()?;
        if count > 5
            || balls > 10
            || starter.hp == 0
            || wild.is_some_and(|m| m.hp == 0)
            || position[1] >= MAP.len()
            || position[0] >= MAP[0].len()
            || MAP[position[1]].as_bytes()[position[0]] == b'#'
        {
            return Err(invalid());
        }
        let mut collection = Vec::new();
        for _ in 0..count {
            collection.push(words.monster(legacy)?);
        }
        let pending = if legacy {
            None
        } else {
            match words.number::<u8>()? {
                0 => None,
                1 => Some(words.monster(false)?),
                _ => return Err(invalid()),
            }
        };
        if (wild.is_some() && pending.is_some()) || pending.is_some_and(|m| m.hp == 0) {
            return Err(invalid());
        }
        game.state = State {
            position,
            balls,
            encounters,
            wins,
            losses,
            catches,
            starter,
            wild,
            pending,
            collection,
        };
        let count = words.number::<usize>()?;
        if count > 1_000_000 || game.created.checked_sub(game.retired) != Some(count as u64) {
            return Err(invalid());
        }
        for index in 0..count {
            let pos = [
                f32::from_bits(words.number()?),
                f32::from_bits(words.number()?),
            ];
            let vel = [
                f32::from_bits(words.number()?),
                f32::from_bits(words.number()?),
            ];
            let lifetime = words.number()?;
            if pos.iter().chain(vel.iter()).any(|v| !v.is_finite())
                || lifetime == 0
                || lifetime > cfg.lifetime
            {
                return Err(invalid());
            }
            let particle = A::Object::emit(pos, vel, lifetime, index as u64);
            game.handles.push(game.alloc.create(particle));
        }
        if words.0.next().is_some() {
            return Err(invalid());
        }
        Ok(game)
    }
}
