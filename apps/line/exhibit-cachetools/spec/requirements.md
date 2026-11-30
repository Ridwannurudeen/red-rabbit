# Requirements: cachetools documented promises

Four behaviours of the open-source cachetools library, each tied to a sentence of its own documentation (`docs/index.rst`). Each sentence was checked at the release tag named in the README, the last release that still carried the bug. The line numbers below are the line numbers at that tag. The pinned base commit is a later release in which all four behaviours are correct.

## Introduction

cachetools provides extensible memoizing collections and decorators. The drill treats each documented promise below as one acceptance criterion and plants one known bug against it.

### Requirement 1: Assigning an already expired value to a TLRUCache

**User Story:** As a caller of a `TLRUCache`, I want an assignment to behave like an assignment to any mutable mapping, so that a value I replace is not silently kept.

#### Acceptance Criteria

1. WHEN a key that is already in a `TLRUCache` is assigned a value whose time-to-use has already expired, THE `TLRUCache` SHALL NOT keep the earlier value readable under that key.
   Documented promise (tag v7.1.4): "a *cache* is a mutable_ mapping_ of a fixed maximum size" (`docs/index.rst:13-14`), read with "Items that expire because they have exceeded their time-to-use will be no longer accessible, and will be removed eventually." (`docs/index.rst:195-196`).

### Requirement 2: Replacing a value with a larger one

**User Story:** As a caller of a size-aware cache, I want a replacement to evict only what it needs, so that unrelated entries stay cached.

#### Acceptance Criteria

1. WHEN a key already in a size-aware `Cache` is assigned a larger value and `currsize - old_value_size + new_value_size <= maxsize`, THE `Cache` SHALL store the replacement without calling `popitem()` or evicting any other entry.
   Documented promise (tag v7.1.6): the cache documents "When a cache is full, :meth:`Cache.__setitem__()` calls :meth:`self.popitem()` repeatedly until there is enough room for the item to be added" (`docs/index.rst:41-43`). For `FIFOCache` only: "deleting the item followed by an insert" (`docs/index.rst:91-93`).

### Requirement 3: Popping from an empty RRCache

**User Story:** As a caller who passes a custom `choice` function to `RRCache`, I want `choice` to receive only non-empty sequences, so that my function never has to handle an empty one.

#### Acceptance Criteria

1. WHEN `popitem()` is called on an empty `RRCache`, THE `RRCache` SHALL raise `KeyError` and SHALL NOT call the custom `choice` function.
   Documented promise (tag v7.2.0): "The optional argument `choice` may specify an alternative function that returns an arbitrary element from a non-empty sequence." (`docs/index.rst:107-110`).

### Requirement 4: Stacked cached decorators

**User Story:** As a caller who stacks `@cached` decorators, I want each wrapper to describe its own cache, so that the attributes I read belong to the wrapper I hold.

#### Acceptance Criteria

1. WHEN one `@cached` wrapper is applied on top of another, THE outer wrapper SHALL expose its own `cache`, `cache_key`, `cache_lock` and `cache_condition` attributes and SHALL NOT expose those of the inner wrapper.
   Documented promise (tag v7.2.2): "The decorator's `cache`, `key`, `lock` and `condition` parameters are also available as :attr:`cache`, :attr:`cache_key`, :attr:`cache_lock` and :attr:`cache_condition` attributes of the memoizing wrapper function." (`docs/index.rst:355-359`).
