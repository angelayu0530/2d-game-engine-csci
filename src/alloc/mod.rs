pub mod arena;
pub mod heap;
pub mod pool;

use std::mem::size_of;

use clap::ValueEnum;

use crate::particle::ParticleType;

#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum)]
pub enum Backend {
    Heap,
    Pool,
    Arena,
}

#[macro_export]
macro_rules! with_allocator {
    ($backend:expr, $func:ident($($arg:expr),* $(,)?)) => {
        match $backend {
            $crate::alloc::Backend::Heap => {
                $func::<$crate::alloc::heap::HeapAllocator>($($arg),*)
            }
            $crate::alloc::Backend::Pool => {
                $func::<$crate::alloc::pool::PoolAllocator>($($arg),*)
            }
            $crate::alloc::Backend::Arena => {
                $func::<$crate::alloc::arena::ArenaAllocator>($($arg),*)
            }
        }
    };
    ($backend:expr, $object:ty, $func:ident($($arg:expr),* $(,)?)) => {
        match $backend {
            $crate::alloc::Backend::Heap => {
                $func::<$crate::alloc::heap::HeapAllocator<$object>>($($arg),*)
            }
            $crate::alloc::Backend::Pool => {
                $func::<$crate::alloc::pool::PoolAllocator<$object>>($($arg),*)
            }
            $crate::alloc::Backend::Arena => {
                $func::<$crate::alloc::arena::ArenaAllocator<$object>>($($arg),*)
            }
        }
    };
}

/// [`with_allocator!`] for a `--particle-type` choice as well as a backend.
#[macro_export]
macro_rules! with_particle_allocator {
    ($kind:expr, $backend:expr, $func:ident($($arg:expr),* $(,)?)) => {
        match $kind {
            $crate::particle::ParticleKind::Spark => {
                $crate::with_allocator!($backend, $crate::particle::Spark, $func($($arg),*))
            }
            $crate::particle::ParticleKind::Standard => {
                $crate::with_allocator!($backend, $crate::particle::Particle, $func($($arg),*))
            }
            $crate::particle::ParticleKind::Smoke => {
                $crate::with_allocator!($backend, $crate::particle::Smoke, $func($($arg),*))
            }
            $crate::particle::ParticleKind::Debris => {
                $crate::with_allocator!($backend, $crate::particle::Debris, $func($($arg),*))
            }
        }
    };
}

pub trait Allocator {
    type Object: ParticleType;
    type Handle: Copy;

    const NAME: &'static str;

    fn with_capacity(capacity: usize) -> Self;
    fn create(&mut self, object: Self::Object) -> Self::Handle;
    fn get(&self, handle: Self::Handle) -> &Self::Object;
    fn get_mut(&mut self, handle: Self::Handle) -> &mut Self::Object;
    fn retire(&mut self, handle: Self::Handle);
    fn reclaim(&mut self);
    fn live_count(&self) -> usize;
    fn reserved_bytes(&self) -> usize;

    fn live_bytes(&self) -> usize {
        self.live_count() * size_of::<Self::Object>()
    }
}

#[cfg(test)]
mod tests {
    use std::fmt::Debug;

    use clap::ValueEnum;

    use super::{
        Allocator, Backend, arena::ArenaAllocator, heap::HeapAllocator, pool::PoolAllocator,
    };
    use crate::particle::Particle;

    #[test]
    fn every_backend_dispatches_to_the_allocator_it_names() {
        fn name<A: Allocator>() -> &'static str {
            A::NAME
        }
        for &backend in Backend::value_variants() {
            let flag = backend.to_possible_value().unwrap();
            assert_eq!(crate::with_allocator!(backend, name()), flag.get_name());
        }
    }

    fn particle(i: usize) -> Particle {
        let x = i as f32;
        Particle {
            pos: [x, -x],
            vel: [x * 0.5, 1.0],
            lifetime: i as u32,
        }
    }

    fn churn_keeps_values<A: Allocator<Object = Particle>>() {
        let mut alloc = A::with_capacity(8);
        let mut live: Vec<(A::Handle, usize)> =
            (0..5_000).map(|i| (alloc.create(particle(i)), i)).collect();

        let mut kept = Vec::new();
        for (n, (handle, i)) in live.drain(..).enumerate() {
            if n % 2 == 0 {
                alloc.retire(handle);
            } else {
                kept.push((handle, i));
            }
        }
        kept.extend((5_000..7_500).map(|i| (alloc.create(particle(i)), i)));
        assert_eq!(alloc.live_count(), kept.len(), "{}", A::NAME);
        assert_eq!(
            alloc.live_bytes(),
            kept.len() * size_of::<Particle>(),
            "{}",
            A::NAME
        );

        for &(handle, _) in &kept {
            alloc.get_mut(handle).lifetime += 1;
        }
        for &(handle, i) in &kept {
            let expected = Particle {
                lifetime: i as u32 + 1,
                ..particle(i)
            };
            assert_eq!(*alloc.get(handle), expected, "{} handle for {i}", A::NAME);
        }

        for (handle, _) in kept {
            alloc.retire(handle);
        }
        assert_eq!(alloc.live_count(), 0, "{}", A::NAME);
        alloc.reclaim();
    }

    fn reclaim_reuses_storage<A: Allocator<Object = Particle>>() {
        let mut alloc = A::with_capacity(0);
        let mut reserved = Vec::new();
        for _ in 0..2 {
            let handles: Vec<_> = (0..3_000).map(|i| alloc.create(particle(i))).collect();
            reserved.push(alloc.reserved_bytes());
            for handle in handles {
                alloc.retire(handle);
            }
            alloc.reclaim();
        }
        assert_eq!(reserved[0], reserved[1], "{}", A::NAME);
    }

    const MASS: usize = 1_000_000;

    fn mass_create_and_retire<A: Allocator<Object = Particle>>()
    where
        A::Handle: Ord + Debug,
    {
        for capacity in [0, MASS] {
            let mut alloc = A::with_capacity(capacity);
            for batch in 0..3 {
                if batch == 2 {
                    alloc.reclaim();
                }
                let ctx = format!("{} capacity {capacity} batch {batch}", A::NAME);
                let offset = batch * MASS;

                let mut handles = Vec::with_capacity(MASS);
                for i in 0..MASS {
                    let expected = particle(offset + i);
                    let handle = alloc.create(expected);
                    assert_eq!(
                        *alloc.get(handle),
                        expected,
                        "{ctx}: key for object {i} resolves to the wrong particle"
                    );
                    handles.push(handle);
                }
                assert_eq!(alloc.live_count(), MASS, "{ctx}");

                for (i, &handle) in handles.iter().enumerate() {
                    assert_eq!(
                        *alloc.get(handle),
                        particle(offset + i),
                        "{ctx}: object {i} changed after later creates"
                    );
                }

                let mut sorted = handles.clone();
                sorted.sort_unstable();
                if let Some(pair) = sorted.windows(2).find(|pair| pair[0] == pair[1]) {
                    panic!("{ctx}: key {:?} handed out twice", pair[0]);
                }

                for handle in handles {
                    alloc.retire(handle);
                }
                assert_eq!(alloc.live_count(), 0, "{ctx}");
            }
            alloc.reclaim();
        }
    }

    #[test]
    fn heap_churn_keeps_values() {
        churn_keeps_values::<HeapAllocator>();
    }

    #[test]
    fn pool_churn_keeps_values() {
        churn_keeps_values::<PoolAllocator>();
    }

    #[test]
    fn arena_churn_keeps_values() {
        churn_keeps_values::<ArenaAllocator>();
    }

    #[test]
    fn pool_reclaim_reuses_storage() {
        reclaim_reuses_storage::<PoolAllocator>();
    }

    #[test]
    fn arena_reclaim_reuses_storage() {
        reclaim_reuses_storage::<ArenaAllocator>();
    }

    #[test]
    fn heap_mass_create_and_retire() {
        mass_create_and_retire::<HeapAllocator>();
    }

    #[test]
    fn pool_mass_create_and_retire() {
        mass_create_and_retire::<PoolAllocator>();
    }

    #[test]
    fn arena_mass_create_and_retire() {
        mass_create_and_retire::<ArenaAllocator>();
    }

    #[test]
    fn pool_recycles_retired_slots() {
        let mut pool = PoolAllocator::with_capacity(4);
        let a = pool.create(particle(1));
        let _b = pool.create(particle(2));
        pool.retire(a);
        let c = pool.create(particle(3));
        assert_eq!(c, a);
        assert_eq!(*pool.get(c), particle(3));
    }

    #[cfg(debug_assertions)]
    #[test]
    #[should_panic(expected = "not live")]
    fn pool_rejects_double_retire() {
        let mut pool = PoolAllocator::with_capacity(4);
        let a = pool.create(particle(1));
        pool.retire(a);
        pool.retire(a);
    }

    #[test]
    #[should_panic(expected = "live arena objects")]
    fn arena_reclaim_rejects_live_objects() {
        let mut arena = ArenaAllocator::with_capacity(4);
        arena.create(particle(1));
        arena.reclaim();
    }
}
