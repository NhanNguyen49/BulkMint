begin;

drop policy card_images_objects_insert_own on storage.objects;
drop policy card_images_objects_select_own on storage.objects;
drop policy card_images_objects_delete_own on storage.objects;

create policy card_images_objects_insert_own
on storage.objects for insert to authenticated
with check (
  bucket_id = 'card-images'
  and owner_id = (select auth.uid()::text)
  and storage.extension(name) = any (array['jpg', 'png', 'webp', 'heic', 'heif', 'avif'])
  and (
    (
      array_length(storage.foldername(name), 1) = 2
      and (storage.foldername(name))[1] = (select auth.uid()::text)
      and exists (
        select 1 from public.card_images as card_image
        where card_image.owner_id = (select auth.uid())
          and card_image.card_id is not null
          and card_image.card_id::text = (storage.foldername(name))[2]
          and card_image.storage_bucket = bucket_id
          and card_image.storage_path = name
          and storage.filename(name) = card_image.id::text || '.' || storage.extension(name)
          and card_image.status = 'pending'
      )
    )
    or (
      array_length(storage.foldername(name), 1) = 2
      and (storage.foldername(name))[1] = (select auth.uid()::text)
      and (storage.foldername(name))[2] = 'analysis'
      and exists (
        select 1 from public.card_images as card_image
        where card_image.owner_id = (select auth.uid())
          and card_image.card_id is null
          and card_image.storage_bucket = bucket_id
          and card_image.storage_path = name
          and storage.filename(name) = card_image.id::text || '.' || storage.extension(name)
          and card_image.status in ('pending', 'removed')
      )
    )
  )
);

create policy card_images_objects_select_own
on storage.objects for select to authenticated
using (
  bucket_id = 'card-images'
  and owner_id = (select auth.uid()::text)
  and (
    (
      array_length(storage.foldername(name), 1) = 2
      and (storage.foldername(name))[1] = (select auth.uid()::text)
      and (storage.foldername(name))[2] <> 'analysis'
      and exists (
        select 1 from public.card_images as card_image
        where card_image.owner_id = (select auth.uid())
          and card_image.card_id is not null
          and card_image.card_id::text = (storage.foldername(name))[2]
          and card_image.storage_bucket = bucket_id
          and card_image.storage_path = name
          and storage.filename(name) = card_image.id::text || '.' || storage.extension(name)
          and card_image.status = 'active'
      )
    )
    or (
      array_length(storage.foldername(name), 1) = 2
      and (storage.foldername(name))[1] = (select auth.uid()::text)
      and (storage.foldername(name))[2] = 'analysis'
      and exists (
        select 1 from public.card_images as card_image
        where card_image.owner_id = (select auth.uid())
          and card_image.card_id is null
          and card_image.storage_bucket = bucket_id
          and card_image.storage_path = name
          and storage.filename(name) = card_image.id::text || '.' || storage.extension(name)
          and card_image.status = 'active'
      )
    )
  )
);

create policy card_images_objects_delete_own
on storage.objects for delete to authenticated
using (
  bucket_id = 'card-images'
  and owner_id = (select auth.uid()::text)
  and (
    (
      array_length(storage.foldername(name), 1) = 2
      and (storage.foldername(name))[1] = (select auth.uid()::text)
      and (storage.foldername(name))[2] <> 'analysis'
      and exists (
        select 1 from public.card_images as card_image
        where card_image.owner_id = (select auth.uid())
          and card_image.card_id is not null
          and card_image.card_id::text = (storage.foldername(name))[2]
          and card_image.storage_bucket = bucket_id
          and card_image.storage_path = name
          and storage.filename(name) = card_image.id::text || '.' || storage.extension(name)
          and card_image.status in ('pending', 'active', 'failed')
      )
    )
    or (
      array_length(storage.foldername(name), 1) = 2
      and (storage.foldername(name))[1] = (select auth.uid()::text)
      and (storage.foldername(name))[2] = 'analysis'
      and exists (
        select 1 from public.card_images as card_image
        where card_image.owner_id = (select auth.uid())
          and card_image.card_id is null
          and card_image.storage_bucket = bucket_id
          and card_image.storage_path = name
          and storage.filename(name) = card_image.id::text || '.' || storage.extension(name)
          and card_image.status in ('removed', 'active', 'failed')
      )
    )
  )
);

commit;
