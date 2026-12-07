use std::{f32::consts::TAU, mem::size_of};

use clap::ValueEnum;

const WORLD: f32 = 1024.0;
const MAX_SPEED: f32 = 64.0;
const GRAVITY: f32 = 9.8;
const MIN_LIFETIME: u32 = 60;
const LIFETIME_SPREAD: u32 = 240;

/// An object stored through an allocator: the basic workload seeds them, the
/// games emit them as effects. The types differ in size and update cost, so
/// allocators can be compared across both.
pub trait ParticleType: Copy {
    const NAME: &'static str;

    /// A game effect at `pos` moving at `vel` (pixels per second) that dies
    /// after `lifetime` updates. `seed` fills in the fields only this type has.
    fn emit(pos: [f32; 2], vel: [f32; 2], lifetime: u32, seed: u64) -> Self;
    fn update(&mut self, dt: f32);
    fn pos(&self) -> [f32; 2];
    fn vel(&self) -> [f32; 2];
    fn lifetime(&self) -> u32;
    /// Every field, for checksums.
    fn words(&self) -> impl Iterator<Item = u32>;

    /// The `index`th object of the basic workload, spread over the world.
    fn seeded(index: usize) -> Self {
        let (pos, vel, lifetime, seed) = motion(index);
        Self::emit(pos, vel, lifetime, seed)
    }

    /// The `index`th object of a burst from `origin`.
    fn at(index: usize, origin: [f32; 2], lifetime: u32) -> Self {
        let (_, vel, _, seed) = motion(index);
        let pos = [origin[0] + vel[0] * 0.25, origin[1] + vel[1] * 0.25];
        Self::emit(pos, vel, lifetime, seed)
    }

    fn checksum(&self, hash: u64) -> u64 {
        self.words().fold(hash, |hash, word| {
            (hash ^ u64::from(word)).wrapping_mul(0x0100_0000_01B3)
        })
    }
}

/// `--particle-type` on every benchmark binary.
#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum)]
pub enum ParticleKind {
    /// 8 B: fixed-point position, integer-only update
    Spark,
    /// 20 B: the original particle
    Standard,
    /// 48 B: drag, buoyancy, growth, spin, and fade
    Smoke,
    /// 128 B: bouncing shard with an 11-point trail
    Debris,
}

/// Position, velocity, lifetime, and a seed for the other fields.
fn motion(index: usize) -> ([f32; 2], [f32; 2], u32, u64) {
    let a = splitmix64(index as u64);
    let b = splitmix64(a);
    let c = splitmix64(b);
    (
        [unit(a as u32) * WORLD, unit((a >> 32) as u32) * WORLD],
        [
            signed_unit(b as u32) * MAX_SPEED,
            signed_unit((b >> 32) as u32) * MAX_SPEED,
        ],
        MIN_LIFETIME + (c % u64::from(LIFETIME_SPREAD)) as u32,
        c,
    )
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Particle {
    pub pos: [f32; 2],
    pub vel: [f32; 2],
    pub lifetime: u32,
}

impl ParticleType for Particle {
    const NAME: &'static str = "standard";

    fn emit(pos: [f32; 2], vel: [f32; 2], lifetime: u32, _seed: u64) -> Self {
        Self { pos, vel, lifetime }
    }

    fn update(&mut self, dt: f32) {
        self.vel[1] -= GRAVITY * dt;
        self.pos[0] += self.vel[0] * dt;
        self.pos[1] += self.vel[1] * dt;
        self.lifetime = self.lifetime.saturating_sub(1);
    }

    fn pos(&self) -> [f32; 2] {
        self.pos
    }

    fn vel(&self) -> [f32; 2] {
        self.vel
    }

    fn lifetime(&self) -> u32 {
        self.lifetime
    }

    fn words(&self) -> impl Iterator<Item = u32> {
        [
            self.pos[0].to_bits(),
            self.pos[1].to_bits(),
            self.vel[0].to_bits(),
            self.vel[1].to_bits(),
            self.lifetime,
        ]
        .into_iter()
    }
}

/// Spark positions are in 1/64 px, so they wrap every 1024 px.
const SPARK_UNITS: f32 = 64.0;
/// Sparks move a fixed distance per update, as if every step were 1/60 s.
const SPARK_STEP: f32 = 1.0 / 60.0;

/// The smallest type: fixed-point position that wraps around the world, a
/// per-step velocity of at most 2 px, and integer-only updates that ignore
/// `dt`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Spark {
    pub pos: [u16; 2],
    pub vel: [i8; 2],
    pub lifetime: u16,
}

impl ParticleType for Spark {
    const NAME: &'static str = "spark";

    fn emit(pos: [f32; 2], vel: [f32; 2], lifetime: u32, _seed: u64) -> Self {
        Self {
            pos: pos.map(|p| (p * SPARK_UNITS) as i32 as u16),
            vel: vel.map(|v| (v * SPARK_STEP * SPARK_UNITS).round().clamp(-128.0, 127.0) as i8),
            lifetime: lifetime.min(u32::from(u16::MAX)) as u16,
        }
    }

    fn update(&mut self, _dt: f32) {
        self.pos[0] = self.pos[0].wrapping_add_signed(i16::from(self.vel[0]));
        self.pos[1] = self.pos[1].wrapping_add_signed(i16::from(self.vel[1]));
        self.lifetime = self.lifetime.saturating_sub(1);
    }

    fn pos(&self) -> [f32; 2] {
        self.pos.map(|p| f32::from(p) / SPARK_UNITS)
    }

    fn vel(&self) -> [f32; 2] {
        self.vel.map(|v| f32::from(v) / SPARK_UNITS / SPARK_STEP)
    }

    fn lifetime(&self) -> u32 {
        u32::from(self.lifetime)
    }

    fn words(&self) -> impl Iterator<Item = u32> {
        [
            u32::from(self.pos[0]) | u32::from(self.pos[1]) << 16,
            u32::from(self.vel[0] as u8) | u32::from(self.vel[1] as u8) << 8,
            u32::from(self.lifetime),
        ]
        .into_iter()
    }
}

const BUOYANCY: f32 = 12.0;

/// A rising, growing, spinning puff that slows under drag and fades out:
/// more fields and more arithmetic per update than [`Particle`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Smoke {
    pub pos: [f32; 2],
    pub vel: [f32; 2],
    pub radius: f32,
    pub growth: f32,
    pub rotation: f32,
    pub spin: f32,
    pub drag: f32,
    pub rgba: u32,
    pub age: u32,
    pub lifetime: u32,
}

impl ParticleType for Smoke {
    const NAME: &'static str = "smoke";

    fn emit(pos: [f32; 2], vel: [f32; 2], lifetime: u32, seed: u64) -> Self {
        let a = splitmix64(seed);
        let b = splitmix64(a);
        let gray = 0x60 + (b >> 56) as u32 / 4;
        Self {
            pos,
            vel,
            radius: 2.0 + 4.0 * unit(a as u32),
            growth: 4.0 + 8.0 * unit((a >> 32) as u32),
            rotation: TAU * unit(b as u32),
            spin: signed_unit((b >> 16) as u32) * TAU / 2.0,
            drag: 0.5 + 1.5 * unit((b >> 32) as u32),
            rgba: gray << 24 | gray << 16 | gray << 8 | 0xFF,
            age: 0,
            lifetime,
        }
    }

    fn update(&mut self, dt: f32) {
        let keep = (1.0 - self.drag * dt).max(0.0);
        self.vel[0] *= keep;
        self.vel[1] = self.vel[1] * keep + BUOYANCY * dt;
        self.pos[0] += self.vel[0] * dt;
        self.pos[1] += self.vel[1] * dt;
        self.radius += self.growth * dt;
        self.rotation = (self.rotation + self.spin * dt).rem_euclid(TAU);
        self.lifetime = self.lifetime.saturating_sub(1);
        self.age += 1;
        let alpha = 255 * self.lifetime / (self.age + self.lifetime);
        self.rgba = self.rgba & !0xFF | alpha;
    }

    fn pos(&self) -> [f32; 2] {
        self.pos
    }

    fn vel(&self) -> [f32; 2] {
        self.vel
    }

    fn lifetime(&self) -> u32 {
        self.lifetime
    }

    fn words(&self) -> impl Iterator<Item = u32> {
        [
            self.pos[0].to_bits(),
            self.pos[1].to_bits(),
            self.vel[0].to_bits(),
            self.vel[1].to_bits(),
            self.radius.to_bits(),
            self.growth.to_bits(),
            self.rotation.to_bits(),
            self.spin.to_bits(),
            self.drag.to_bits(),
            self.rgba,
            self.age,
            self.lifetime,
        ]
        .into_iter()
    }
}

const DEBRIS_GRAVITY: f32 = 10.0 * GRAVITY;
const DEBRIS_TRAIL: usize = 11;

/// A heavy shard that accelerates toward y = 0, bounces off it losing
/// energy, spins, and records its recent positions in a ring buffer for
/// drawing a motion trail. Two cache lines per object, of which each update
/// touches the header and one trail slot.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Debris {
    pub pos: [f32; 2],
    pub vel: [f32; 2],
    pub angle: f32,
    pub spin: f32,
    pub restitution: f32,
    pub lifetime: u32,
    pub head: u32,
    pub bounces: u32,
    pub trail: [[f32; 2]; DEBRIS_TRAIL],
}

impl ParticleType for Debris {
    const NAME: &'static str = "debris";

    fn emit(pos: [f32; 2], vel: [f32; 2], lifetime: u32, seed: u64) -> Self {
        let a = splitmix64(seed);
        Self {
            pos,
            vel,
            angle: TAU * unit(a as u32),
            spin: signed_unit((a >> 16) as u32) * TAU,
            restitution: 0.3 + 0.4 * unit((a >> 32) as u32),
            lifetime,
            head: 0,
            bounces: 0,
            trail: [pos; DEBRIS_TRAIL],
        }
    }

    fn update(&mut self, dt: f32) {
        self.vel[1] -= DEBRIS_GRAVITY * dt;
        self.pos[0] += self.vel[0] * dt;
        self.pos[1] += self.vel[1] * dt;
        if self.pos[1] < 0.0 {
            self.pos[1] = -self.pos[1];
            self.vel[1] = -self.vel[1] * self.restitution;
            self.vel[0] *= self.restitution;
            self.bounces += 1;
        }
        self.angle = (self.angle + self.spin * dt).rem_euclid(TAU);
        self.trail[self.head as usize] = self.pos;
        self.head = (self.head + 1) % DEBRIS_TRAIL as u32;
        self.lifetime = self.lifetime.saturating_sub(1);
    }

    fn pos(&self) -> [f32; 2] {
        self.pos
    }

    fn vel(&self) -> [f32; 2] {
        self.vel
    }

    fn lifetime(&self) -> u32 {
        self.lifetime
    }

    fn words(&self) -> impl Iterator<Item = u32> {
        let header = [
            self.pos[0].to_bits(),
            self.pos[1].to_bits(),
            self.vel[0].to_bits(),
            self.vel[1].to_bits(),
            self.angle.to_bits(),
            self.spin.to_bits(),
            self.restitution.to_bits(),
            self.lifetime,
            self.head,
            self.bounces,
        ];
        let trail = self.trail.iter().flatten().map(|v| v.to_bits());
        header.into_iter().chain(trail)
    }
}

const _: () = assert!(size_of::<Spark>() == 8);
const _: () = assert!(size_of::<Particle>() == 20);
const _: () = assert!(size_of::<Smoke>() == 48);
const _: () = assert!(size_of::<Debris>() == 128);

pub(crate) fn splitmix64(x: u64) -> u64 {
    let mut z = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

pub(crate) fn unit(bits: u32) -> f32 {
    (bits >> 8) as f32 / (1u32 << 24) as f32
}

pub(crate) fn signed_unit(bits: u32) -> f32 {
    unit(bits) * 2.0 - 1.0
}
