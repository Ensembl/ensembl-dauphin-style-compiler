use std::collections::HashMap;
use std::future::Future;
use std::sync::{ Arc, Mutex };
use std::hash::Hash;
use std::pin::Pin;
use commander::{ FusePromise, PromiseFuture };
use super::lrucache::Cache;
use peregrine_toolkit::lock;

pub enum MemoizedType {
    Store,
    Cache(usize),
    None
}

enum MemoizedStore<K,V> {
    Complete(HashMap<K,Arc<V>>),
    LruCache(Cache<K,Arc<V>>),
    None
}

impl<K,V> MemoizedStore<K,V> where K: Clone+Eq+Hash {
    fn new(kind: MemoizedType) -> MemoizedStore<K,V> {
        match kind {
            MemoizedType::Store => MemoizedStore::Complete(HashMap::new()),
            MemoizedType::Cache(size) => MemoizedStore::LruCache(Cache::new(size)),
            MemoizedType::None => MemoizedStore::None
        }
    }

    fn insert(&mut self, k: K, v: Arc<V>) {
        match self {
            MemoizedStore::Complete(hm) => { hm.insert(k,v); },
            MemoizedStore::LruCache(c) => { c.put(&k,v); },
            MemoizedStore::None => {},
        }
    }

    fn get(&mut self, k: &K) -> Option<&Arc<V>> {
        match self {
            MemoizedStore::Complete(hm) => { hm.get(k) },
            MemoizedStore::LruCache(c) => { c.get(k) },
            MemoizedStore::None => { None }
        }
    }
}

struct MemoizedState<K: Clone+Eq+Hash,V> {
    known: MemoizedStore<K,V>,
    pending: HashMap<K,FusePromise<Arc<V>>>
}

impl<K: Clone+Eq+Hash,V> MemoizedState<K,V> {
    fn new(kind: MemoizedType) -> MemoizedState<K,V> {
        MemoizedState {
            known: MemoizedStore::new(kind),
            pending: HashMap::new()
        }
    }

    pub fn insert(&mut self, key: &K, value: Arc<V>) {
        self.known.insert(key.clone(),value)
    }

    fn try_get(&mut self, key: &K) -> Option<Arc<V>> {
        self.known.get(key).cloned()
    }

    fn get_promise(&mut self, key: &K) -> (PromiseFuture<Arc<V>>,Option<FusePromise<Arc<V>>>) {
        let p = PromiseFuture::new();
        let fuse = if let Some(value) = self.known.get(key) {
            /* already known: satisfy immediately; don't run future */
            p.satisfy(value.clone());
            None
        } else if let Some(fuse) = self.pending.get_mut(key) {
            /* already pending: add to list; don't run future */
            fuse.add(p.clone());
            None
        } else {
            /* not known: create a future and tell caller to run */
            let fuse = FusePromise::new();
            fuse.add(p.clone());
            self.pending.insert(key.clone(),fuse.clone());
            Some(fuse)
        };
        (p,fuse)
    }
}

impl<K: Clone+Eq+Hash,V: 'static> MemoizedState<K,V> {
    fn try_underway(&mut self, key: &K) -> PromiseFuture<Option<Arc<V>>> {
        let p = PromiseFuture::new();
        if let Some(value) = self.known.get(key) {
            /* already known: satisfy immediately; don't run future */
            p.satisfy(Some(value.clone()));
        } else if let Some(fuse) = self.pending.get_mut(key) {
            /* already pending: add to list; don't run future */
            let fuse2 = FusePromise::new();
            fuse.add_downstream(&fuse2,|x| Some(x.clone()));
            fuse2.add(p.clone());
        } else {
            /* not known: create a future and tell caller to run */
            p.satisfy(None);
        };
        p
    }
}

#[derive(Clone)]
pub struct Memoized<K: Clone+Hash+Eq,V> {
    resolver: Arc<Box<dyn (Fn(&Memoized<K,V>,&K) -> Pin<Box<dyn Future<Output=V>>>) + 'static>>,
    state: Arc<Mutex<MemoizedState<K,V>>>
}

impl<K: Clone+Hash+Eq,V> Memoized<K,V> {
    pub fn new<F>(kind: MemoizedType, cb: F) -> Memoized<K,V> where F: Fn(&Memoized<K,V>,&K) -> Pin<Box<dyn Future<Output=V>>> + 'static {
        Memoized {
            state: Arc::new(Mutex::new(MemoizedState::new(kind))),
            resolver: Arc::new(Box::new(cb))
        }
    }

    pub fn warm(&self, key: &K, value: V) {
        lock!(self.state).insert(key,Arc::new(value));
    }

    pub async fn get(&self, key: &K) -> Arc<V> {
        let mut state = lock!(self.state);
        let (value_future, pending_value) = state.get_promise(key);

        drop(state);

        if let Some(pending_value) = pending_value {
            let resolved_value = Arc::new((self.resolver)(self, key).await);
            let mut state = lock!(self.state);

            state.insert(key, resolved_value.clone());
            state.pending.remove(key);

            drop(state);

            pending_value.fuse(resolved_value);
        }

        value_future.await
    }

    pub fn try_get(&self, key: &K) -> Option<Arc<V>> {
        lock!(self.state).try_get(key)
    }
}

impl<K: Clone+Hash+Eq,V: 'static> Memoized<K,V> {
    pub async fn try_underway(&self, key: &K) -> Option<Arc<V>> {
        let p = lock!(self.state).try_underway(key);
        p.await
    }
}

#[cfg(test)]
mod test {
    use std::sync::atomic::{ AtomicUsize, Ordering };
    use futures::executor::block_on;
    use futures::future::ready;
    use futures::join;
    use super::*;

    #[test]
    fn evicted_value_is_dropped() {
        let memoized = Memoized::<u32, u32>::new(MemoizedType::Cache(4), |_, key| {
            Box::pin(ready(key * 10))
        });

        let evicted_value = Arc::downgrade(&block_on(memoized.get(&0)));
        assert!(evicted_value.upgrade().is_some());

        for newer_key in 1..5 {
            block_on(memoized.get(&newer_key));
        }

        assert!(evicted_value.upgrade().is_none());
    }

    #[test]
    fn concurrent_gets_resolve_once() {
        let resolve_count = Arc::new(AtomicUsize::new(0));
        let resolver_ready = PromiseFuture::new();

        let memoized = Memoized::<u32, u32>::new(MemoizedType::Cache(4), {
            let resolve_count = resolve_count.clone();
            let resolver_ready = resolver_ready.clone();

            move |_, key| {
                resolve_count.fetch_add(1, Ordering::SeqCst);

                let value = key * 10;
                let resolver_ready = resolver_ready.clone();

                Box::pin(async move {
                    resolver_ready.await;
                    value
                })
            }
        });

        let (first_value, second_value, _) = block_on(async {
            join!(
                memoized.get(&1),
                memoized.get(&1),
                async { resolver_ready.satisfy(()) }
            )
        });

        assert_eq!((10, 10), (*first_value, *second_value));
        assert_eq!(1, resolve_count.load(Ordering::SeqCst));
    }

    #[test]
    fn uncached_value_resolves_again() {
        let resolve_count = Arc::new(AtomicUsize::new(0));

        let memoized = Memoized::<u32, u32>::new(MemoizedType::None, {
            let resolve_count = resolve_count.clone();

            move |_, key| {
                resolve_count.fetch_add(1, Ordering::SeqCst);
                Box::pin(ready(key * 10))
            }
        });

        block_on(memoized.get(&1));
        block_on(memoized.get(&1));

        assert_eq!(2, resolve_count.load(Ordering::SeqCst));
    }
}
