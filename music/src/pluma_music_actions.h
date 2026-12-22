/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_types.h"

namespace Ui::Menu {
struct MenuCallback;
} // namespace Ui::Menu

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

// What is done with a track, an album, an artist or a playlist from a row, a
// header or a menu; a refusal of the server is told in a toast.

void ToggleSaved(
	not_null<Window::SessionController*> controller,
	const Track &track);
void ToggleSaved(
	not_null<Window::SessionController*> controller,
	const Album &album);
void ToggleSaved(
	not_null<Window::SessionController*> controller,
	const Artist &artist);
void ToggleSaved(
	not_null<Window::SessionController*> controller,
	const Playlist &playlist);

// The menu of a message forwards it by itself.
enum class TrackPlace {
	Section,
	Message,
};
void AddTrackActions(
	not_null<Window::SessionController*> controller,
	const Track &track,
	const Ui::Menu::MenuCallback &add,
	TrackPlace place = TrackPlace::Section);

// Downloads a track, stops that or deletes what was downloaded.
void ToggleDownloaded(
	not_null<Window::SessionController*> controller,
	const Track &track);

void PlayAlbum(
	not_null<Window::SessionController*> controller,
	AlbumId id);

// Chooses one of the person's playlists, or makes a new one, for tracks.
void ShowAddToPlaylist(
	not_null<Window::SessionController*> controller,
	std::vector<TrackId> tracks);

// A new playlist with these tracks; opened once it is there if asked.
void ShowCreatePlaylist(
	not_null<Window::SessionController*> controller,
	std::vector<TrackId> tracks,
	bool open);
void ShowEditPlaylist(
	not_null<Window::SessionController*> controller,
	const Playlist &playlist);
void ShowDeletePlaylist(
	not_null<Window::SessionController*> controller,
	const Playlist &playlist,
	Fn<void()> done);
void ShowClearHistory(not_null<Window::SessionController*> controller);
void ShowRemoveDownloads(not_null<Window::SessionController*> controller);

} // namespace PlumaMusic
