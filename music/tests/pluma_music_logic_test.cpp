// The parts of the Music section that need no app: ci/music_logic_test.py
// compiles this file alone and runs it.
#include "../src/pluma_music_layout.h"
#include "../src/pluma_music_order.h"
#include "../src/pluma_music_palette.h"
#include "../src/pluma_music_report.h"

#include <cstdio>
#include <set>

using namespace PlumaMusic;

namespace {

auto Failures = 0;

#define CHECK(condition) \
	((condition) ? void() : void((++Failures, std::printf( \
		"%s:%d: %s\n", __FILE__, __LINE__, #condition))))

using Key = PlayOrder::Key;
using Keys = std::vector<Key>;

[[nodiscard]] PlayOrder Make(Keys keys, Key current) {
	// "Random" takes the first of the rest: a fixed, thorough mix.
	auto result = PlayOrder([](int) { return 0; });
	result.reset(std::move(keys), current);
	return result;
}

[[nodiscard]] Keys Forward(PlayOrder &order, int limit = 100) {
	auto result = Keys();
	while (limit--) {
		const auto next = order.step(1, [](Key) { return true; });
		if (!next) {
			break;
		}
		order.setCurrent(*next);
		result.push_back(*next);
	}
	return result;
}

const auto Any = [](Key) { return true; };

void TestPlace() {
	const auto same = [](QueuePart part, int from, int till) {
		return part.from == from && part.till == till;
	};
	CHECK(same(KeptPart(10, 9, 200, 50), 0, 10));
	CHECK(same(KeptPart(1000, 0, 200, 50), 0, 200));
	CHECK(same(KeptPart(1000, 400, 200, 50), 350, 550));
	// Near the end more of what was before stays.
	CHECK(same(KeptPart(1000, 999, 200, 50), 800, 1000));

	CHECK(TakeOver(61'000, 200'000) == 61'000);
	CHECK(TakeOver(198'500, 200'000) == 0);
	CHECK(TakeOver(250'000, 200'000) == 0);
	CHECK(TakeOver(-5, 200'000) == 0);
	CHECK(TakeOver(61'000, 0) == 61'000);
}

void TestOrder() {
	auto order = Make({ 1, 2, 3, 4 }, 2);
	CHECK(order.step(1, Any) == Key(3));
	CHECK(order.step(-1, Any) == Key(1));
	CHECK((Forward(order) == Keys{ 3, 4 }));
	CHECK(!order.step(1, Any));

	// A lost track is passed by, not stopped at.
	order = Make({ 1, 2, 3, 4 }, 1);
	CHECK(order.step(1, [](Key key) { return key > 3; }) == Key(4));
	CHECK(!order.step(1, [](Key key) { return key < 2; }));

	order.setRepeat(true);
	order.setCurrent(4);
	CHECK(order.step(1, Any) == Key(1));
	order.setCurrent(1);
	CHECK(order.step(-1, Any) == Key(4));

	// A queue of one has nowhere to go even when repeated.
	order = Make({ 7 }, 7);
	order.setRepeat(true);
	CHECK(!order.step(1, Any));

	order = Make({ 1, 2, 3 }, 2);
	order.setMode(PlayOrder::Mode::Reverse);
	CHECK((Forward(order) == Keys{ 1 }));
}

void TestShuffle() {
	auto order = Make({ 1, 2, 3, 4, 5 }, 3);
	order.setMode(PlayOrder::Mode::Shuffle);
	auto played = Forward(order);
	CHECK(played.size() == 4);
	CHECK((std::set<Key>(played.begin(), played.end())
		== std::set<Key>{ 1, 2, 4, 5 }));

	// Turned off, it goes on as listed.
	order.setCurrent(4);
	order.setMode(PlayOrder::Mode::Default);
	CHECK((Forward(order) == Keys{ 5 }));
}

void TestInsert() {
	auto order = Make({ 1, 2, 3 }, 1);
	order.insertNext({ 9, 8 });
	order.append({ 4 });
	CHECK((order.listed() == Keys{ 1, 9, 8, 2, 3, 4 }));
	CHECK((Forward(order) == Keys{ 9, 8, 2, 3, 4 }));

	order = Make({ 1, 2, 3 }, 2);
	order.setMode(PlayOrder::Mode::Shuffle);
	order.insertNext({ 9 });
	CHECK(order.step(1, Any) == Key(9));

	order = Make({ 1, 2 }, 2);
	order.setMode(PlayOrder::Mode::Reverse);
	order.insertNext({ 9 });
	order.append({ 5 });
	CHECK((Forward(order) == Keys{ 9, 1 }));
}

void TestUpcoming() {
	auto order = PlayOrder([](int bound) { return bound - 1; });
	order.reset({ 1, 2, 3, 4, 5 }, 2);
	CHECK((order.upcoming() == Keys{ 3, 4, 5 }));

	// What the person moves in the queue plays in that place.
	CHECK(order.move(5, 3));
	CHECK((order.upcoming() == Keys{ 5, 3, 4 }));
	CHECK((order.listed() == Keys{ 1, 2, 5, 3, 4 }));
	CHECK(order.move(5, std::nullopt));
	CHECK((order.upcoming() == Keys{ 3, 4, 5 }));
	CHECK(order.move(3, 5));
	CHECK((order.upcoming() == Keys{ 4, 3, 5 }));

	// Not what played already, nor before the current one.
	CHECK(!order.move(1, 5));
	CHECK(!order.move(5, 1));
	CHECK(!order.move(5, 2));
	CHECK(!order.move(9, 5));

	order.remove(3);
	CHECK((order.upcoming() == Keys{ 4, 5 }));
	CHECK((order.listed() == Keys{ 1, 2, 4, 5 }));

	order.setMode(PlayOrder::Mode::Reverse);
	CHECK((order.upcoming() == Keys{ 1 }));
	order.setCurrent(5);
	CHECK((order.upcoming() == Keys{ 4, 2, 1 }));
	CHECK(order.move(1, 4));
	CHECK((order.upcoming() == Keys{ 1, 4, 2 }));
	CHECK((order.listed() == Keys{ 2, 4, 1, 5 }));

	// The shuffled order is moved, the queue under it stays as listed.
	order.setMode(PlayOrder::Mode::Shuffle);
	const auto shuffled = order.upcoming();
	CHECK(shuffled.size() == 3);
	CHECK(order.move(shuffled[2], shuffled[0]));
	CHECK((order.upcoming() == Keys{ shuffled[2], shuffled[0], shuffled[1] }));
	CHECK((order.listed() == Keys{ 2, 4, 1, 5 }));

	order.reset({}, std::nullopt);
	CHECK(order.upcoming().empty());
}

void TestReport() {
	using State = PlaybackReport::State;
	using Said = PlaybackReport::Said;
	auto report = PlaybackReport();
	CHECK(!report.dueAt());

	report.update({ 1, State::Playing }, 0);
	CHECK(!report.take(999));
	CHECK((report.take(1000) == Said{ 1, State::Playing }));
	CHECK(!report.take(1001));
	CHECK((report.take(61'000) == Said{ 1, State::Playing }));

	report.update({ 1, State::Paused }, 62'000);
	CHECK((report.take(63'000) == Said{ 1, State::Paused }));
	CHECK(!report.dueAt());
	report.update({ 1, State::Playing }, 70'000);
	CHECK((report.take(71'000) == Said{ 1, State::Playing }));

	// A track that follows at once needs no stop between the two.
	report.update({ 0, State::Stopped }, 80'000);
	report.update({ 2, State::Playing }, 80'100);
	CHECK((report.take(81'100) == Said{ 2, State::Playing }));

	// Skipped ones are not told of.
	report.update({ 3, State::Playing }, 82'000);
	report.update({ 4, State::Playing }, 82'500);
	CHECK(!report.take(83'000));
	CHECK((report.take(83'500) == Said{ 4, State::Playing }));

	report.update({ 0, State::Stopped }, 90'000);
	CHECK((report.take(91'000) == Said{ 4, State::Stopped }));
	CHECK(!report.dueAt());

	// Refused by the limit of the server: again when it may be.
	report.update({ 5, State::Playing }, 100'000);
	const auto said = report.take(101'000);
	CHECK(said.has_value());
	report.refused(*said, 106'000);
	CHECK(!report.take(105'999));
	CHECK((report.take(106'000) == Said{ 5, State::Playing }));
	// An answer that came late is not about what was said since.
	report.update({ 6, State::Playing }, 110'000);
	CHECK((report.take(111'000) == Said{ 6, State::Playing }));
	report.refused({ 5, State::Playing }, 200'000);
	CHECK(report.dueAt() == PlaybackReport::Time(171'000));

	// Paused before it was told of: there is nothing to pause.
	report = PlaybackReport();
	report.update({ 1, State::Playing }, 0);
	report.update({ 1, State::Paused }, 500);
	CHECK(!report.dueAt());
}

void TestPalette() {
	for (auto start = 0; start != 3 * kOrderedPalettes; ++start) {
		for (auto i = 0; i != 3 * kOrderedPalettes; ++i) {
			const auto &a = PaletteByPlace(start, i);
			const auto &b = PaletteByPlace(start, i + 1);
			CHECK(a.from != b.from && a.till != b.till);
		}
	}
	CHECK(PaletteBySeed(42).from == PaletteBySeed(42).from);
	CHECK(PaletteBySeed(-5).from != 0);
	for (const auto &palette : kOrderedPalette) {
		CHECK(PaletteAfter(palette).from != palette.from);
	}
}

void TestLayout() {
	// Every width a part of a window may have: the cards seen at once end
	// where the shelf does and one more would not fit.
	for (auto available = 504; available != 2400; ++available) {
		const auto fit = FitCards(available, 20, 148, 204, 16, false);
		const auto taken = fit.columns * fit.width + (fit.columns - 1) * 16;
		CHECK(fit.width >= 148 && fit.width <= 204);
		CHECK(taken <= available && available - taken < fit.columns);
		CHECK((fit.columns + 1) * 148 + fit.columns * 16 > available);
	}
	// Two featured cards share a shelf where three would fit.
	CHECK(FitCards(1200, 2, 300, 700, 16, true).width == 592);
	CHECK(FitCards(1200, 3, 300, 700, 16, true).width == 389);
	// But a single one is not stretched over a large window.
	CHECK(FitCards(1200, 1, 300, 460, 16, true).width == 460);
	// With more than fit the rest are scrolled to.
	CHECK(FitCards(1200, 9, 300, 700, 16, true).columns == 3);
	// A part narrower than a card, and none at all.
	CHECK(FitCards(100, 5, 152, 200, 16, false).columns == 1);
	CHECK(FitCards(100, 5, 152, 200, 16, false).width == 152);
	CHECK(FitCards(1200, 0, 300, 460, 16, true).columns == 3);
}

} // namespace

int main() {
	TestPlace();
	TestOrder();
	TestShuffle();
	TestInsert();
	TestUpcoming();
	TestReport();
	TestPalette();
	TestLayout();
	if (Failures) {
		std::printf("%d failed\n", Failures);
		return 1;
	}
	std::printf("ok\n");
	return 0;
}
