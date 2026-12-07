use std::{marker::PhantomData, mem::size_of};

use crate::{
    alloc::Allocator,
    particle::{Particle, ParticleType},
};

#[derive(Debug, Default)]
pub struct HeapAllocator<T = Particle> {
    live: usize,
    object: PhantomData<T>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Handle(*mut ());

impl<T: ParticleType> Allocator for HeapAllocator<T> {
    type Object = T;
    type Handle = Handle;

    const NAME: &'static str = "heap";

    fn with_capacity(_capacity: usize) -> Self {
        Self {
            live: 0,
            object: PhantomData,
        }
    }

    fn create(&mut self, object: T) -> Self::Handle {
        self.live += 1;
        Handle(Box::into_raw(Box::new(object)).cast())
    }

    fn get(&self, handle: Self::Handle) -> &T {
        unsafe { &*handle.0.cast::<T>() }
    }

    fn get_mut(&mut self, handle: Self::Handle) -> &mut T {
        unsafe { &mut *handle.0.cast::<T>() }
    }

    fn retire(&mut self, handle: Self::Handle) {
        drop(unsafe { Box::from_raw(handle.0.cast::<T>()) });
        self.live -= 1;
    }

    fn reclaim(&mut self) {
        assert_eq!(self.live, 0, "reclaim called with live heap objects");
    }

    fn live_count(&self) -> usize {
        self.live
    }

    fn reserved_bytes(&self) -> usize {
        self.live * size_of::<T>()
    }
}
