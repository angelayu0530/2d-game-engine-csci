use std::{fmt, mem::size_of};

use crate::{
    alloc::Allocator,
    particle::{Particle, ParticleType},
};

const NIL: u32 = u32::MAX;

union Slot<T: Copy> {
    object: T,
    next_free: u32,
}

const _: () = assert!(size_of::<Slot<Particle>>() == size_of::<Particle>());

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Handle(u32);

pub struct PoolAllocator<T: Copy = Particle> {
    slots: Vec<Slot<T>>,
    free_head: u32,
    live: usize,
    #[cfg(debug_assertions)]
    occupied: Vec<bool>,
}

impl<T: Copy> PoolAllocator<T> {
    #[cfg(debug_assertions)]
    fn assert_live(&self, handle: Handle) {
        assert!(
            self.occupied
                .get(handle.0 as usize)
                .copied()
                .unwrap_or(false),
            "pool handle {} is not live",
            handle.0
        );
    }
}

impl<T: ParticleType> Default for PoolAllocator<T> {
    fn default() -> Self {
        Self::with_capacity(0)
    }
}

impl<T: Copy> fmt::Debug for PoolAllocator<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PoolAllocator")
            .field("slots", &self.slots.len())
            .field("capacity", &self.slots.capacity())
            .field("free_head", &self.free_head)
            .field("live", &self.live)
            .finish()
    }
}

impl<T: ParticleType> Allocator for PoolAllocator<T> {
    type Object = T;
    type Handle = Handle;

    const NAME: &'static str = "pool";

    fn with_capacity(capacity: usize) -> Self {
        assert!(
            capacity < NIL as usize,
            "pool capacity exceeds u32 handle space"
        );
        Self {
            slots: Vec::with_capacity(capacity),
            free_head: NIL,
            live: 0,
            #[cfg(debug_assertions)]
            occupied: Vec::with_capacity(capacity),
        }
    }

    fn create(&mut self, object: T) -> Self::Handle {
        let handle = if self.free_head == NIL {
            assert!(
                self.slots.len() < NIL as usize,
                "pool handle space exhausted"
            );
            let handle = self.slots.len() as u32;
            self.slots.push(Slot { object });
            #[cfg(debug_assertions)]
            self.occupied.push(true);
            handle
        } else {
            let handle = self.free_head;
            let slot = &mut self.slots[handle as usize];
            self.free_head = unsafe { slot.next_free };
            *slot = Slot { object };
            #[cfg(debug_assertions)]
            {
                self.occupied[handle as usize] = true;
            }
            handle
        };
        self.live += 1;
        Handle(handle)
    }

    fn get(&self, handle: Self::Handle) -> &T {
        #[cfg(debug_assertions)]
        self.assert_live(handle);
        unsafe { &self.slots[handle.0 as usize].object }
    }

    fn get_mut(&mut self, handle: Self::Handle) -> &mut T {
        #[cfg(debug_assertions)]
        self.assert_live(handle);
        unsafe { &mut self.slots[handle.0 as usize].object }
    }

    fn retire(&mut self, handle: Self::Handle) {
        #[cfg(debug_assertions)]
        {
            self.assert_live(handle);
            self.occupied[handle.0 as usize] = false;
        }
        self.slots[handle.0 as usize].next_free = self.free_head;
        self.free_head = handle.0;
        self.live -= 1;
    }

    fn reclaim(&mut self) {
        assert_eq!(self.live, 0, "reclaim called with live pool objects");
        self.slots.clear();
        self.free_head = NIL;
        #[cfg(debug_assertions)]
        self.occupied.clear();
    }

    fn live_count(&self) -> usize {
        self.live
    }

    fn reserved_bytes(&self) -> usize {
        self.slots.capacity() * size_of::<Slot<T>>()
    }
}
