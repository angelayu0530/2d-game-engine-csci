use std::{mem::size_of, ptr::from_mut};

use crate::{
    alloc::Allocator,
    particle::{Particle, ParticleType},
};

const MIN_BLOCK_SLOTS: usize = 1024;

#[derive(Debug, Default)]
pub struct ArenaAllocator<T = Particle> {
    blocks: Vec<Vec<T>>,
    current: usize,
    live: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Handle(*mut ());

impl<T> ArenaAllocator<T> {
    fn block_with_room(&mut self) -> &mut Vec<T> {
        while let Some(block) = self.blocks.get(self.current) {
            if block.len() < block.capacity() {
                break;
            }
            self.current += 1;
        }
        if self.current == self.blocks.len() {
            let slots = self
                .blocks
                .last()
                .map_or(MIN_BLOCK_SLOTS, |block| block.capacity().saturating_mul(2));
            self.blocks.push(Vec::with_capacity(slots));
        }
        &mut self.blocks[self.current]
    }

    #[cfg(debug_assertions)]
    fn assert_owned(&self, handle: Handle) {
        let ptr = handle.0.cast_const().cast::<T>();
        let owned = self.blocks.iter().any(|block| {
            let start = block.as_ptr();
            ptr >= start && ptr < start.wrapping_add(block.len())
        });
        assert!(
            owned,
            "arena handle {:p} is not a slot of this arena",
            handle.0
        );
    }
}

impl<T: ParticleType> Allocator for ArenaAllocator<T> {
    type Object = T;
    type Handle = Handle;

    const NAME: &'static str = "arena";

    fn with_capacity(capacity: usize) -> Self {
        let blocks = if capacity == 0 {
            Vec::new()
        } else {
            vec![Vec::with_capacity(capacity)]
        };
        Self {
            blocks,
            current: 0,
            live: 0,
        }
    }

    fn create(&mut self, object: T) -> Self::Handle {
        let block = self.block_with_room();
        let index = block.len();
        block.push(object);
        let handle = Handle(from_mut(&mut block[index]).cast());
        self.live += 1;
        handle
    }

    fn get(&self, handle: Self::Handle) -> &T {
        #[cfg(debug_assertions)]
        self.assert_owned(handle);
        unsafe { &*handle.0.cast::<T>() }
    }

    fn get_mut(&mut self, handle: Self::Handle) -> &mut T {
        #[cfg(debug_assertions)]
        self.assert_owned(handle);
        unsafe { &mut *handle.0.cast::<T>() }
    }

    fn retire(&mut self, handle: Self::Handle) {
        #[cfg(debug_assertions)]
        self.assert_owned(handle);
        #[cfg(not(debug_assertions))]
        let _ = handle;
        self.live -= 1;
    }

    fn reclaim(&mut self) {
        assert_eq!(self.live, 0, "reclaim called with live arena objects");
        for block in &mut self.blocks {
            block.clear();
        }
        self.current = 0;
    }

    fn live_count(&self) -> usize {
        self.live
    }

    fn reserved_bytes(&self) -> usize {
        self.blocks
            .iter()
            .map(|block| block.capacity() * size_of::<T>())
            .sum()
    }
}
