# Ruby/Rails Best Practices

## Idiomatic Ruby & Rails

- Follow Ruby style guide (2 spaces, `snake_case`) and avoid mutating string literals in place (stay frozen-string-literal safe)
- Use guard clauses for early returns and `&.` (safe navigation) over nested nil checks
- Use stdlib/ActiveSupport primitives (`||=`, `.present?`, `.blank?`, `.presence`, `.compact_blank`, `.strip`, `Array(...)`, `index_by`) instead of custom whitespace helpers or unnecessary `.to_set` conversions
- Use `%w[]` and `%i[]` for word/symbol arrays; prefer `each` / `map` over `for`
- Keep controllers thin, models focused, and business logic in right-sized service objects or interactors matching the repo
- Avoid N+1 queries — use `includes`, `preload`, `eager_load`, or `index_by`
- Do not skip ActiveRecord validations (`save(validate: false)`, `update_column`) without a documented reason

```ruby
# Before
def process_user(user)
  if user != nil
    if user.active == true
      return user.name.upcase
    else
      return "inactive"
    end
  else
    return "unknown"
  end
end

# After
def process_user(user)
  return "unknown" unless user
  return "inactive" unless user.active?

  user.name.upcase
end
```

## HTTP Clients & Service Boundaries

- Keep each API domain in its own focused client class rather than bolting unrelated endpoints onto an existing client
- Set explicit per-client read and open timeouts; check exact expected 2xx status codes (many HTTP raise-error middlewares do not raise on `204` or `3xx`)
- Strip API keys/tokens before setting headers and ensure auth headers are excluded from exception objects and logs
- Send minimal explicit contract hashes instead of `record.as_json(except: ...)` dumps

## Specs

- Test public contracts and real failure modes (HTTP stubs + factories) — avoid `object.send(:private_method)` hacks or nested mock pyramids
- Keep retry rules in background jobs transient-only (timeouts, 5xx, 429) — remember ActiveJob evaluates `retry_on` / `discard_on` bottom-to-top
