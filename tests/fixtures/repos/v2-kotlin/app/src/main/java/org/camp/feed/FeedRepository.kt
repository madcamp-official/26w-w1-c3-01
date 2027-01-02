package org.camp.feed

object FeedRepository {
    suspend fun posts() = SupabaseProvider.client.from("posts").select()
}
